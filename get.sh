#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# One-line installer for frame-battery on a Steam Frame. Run it as your normal user (it asks for sudo only for the root part):
#
#   curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash
#
# Options go after "bash -s --", for example:   curl -fsSL <url> | bash -s -- --ref v0.3.1 --yes
#
#   --ref REF          the tag, branch or commit to install (default: main). Pin a release tag for a repeatable install.
#   --repo OWNER/NAME  the GitHub repository (default: EpicGazel/frame-battery)
#   --dest DIR         where the plugin folder goes (default: ~/framey/plugins/battery, or ~/.local/share/frame-battery without Framey)
#   --yes, -y          do not ask for confirmation
#   --dry-run          show the plan and change nothing
#   --latest           install the newest release tag instead of main
#   --uninstall        remove the limiter and the folder this script installed
#   --archive-url URL  download this zip instead of the GitHub archive (mirrors, testing)
#   -- ARGS...          everything after -- is passed on to install.sh (or uninstall.sh), for example --adopt
#
# What it does: downloads the repository archive over https, builds the same zip that make-zip.py builds (so only the files meant
# for the headset are kept), unpacks it into the plugin folder, and runs `sudo bash <folder>/install.sh`. Re-running it updates.
# Piping a script into bash runs code you have not read: to read it first, download it, open it, then run it:
#   curl -fsSLo get.sh https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh ; less get.sh ; bash get.sh
#
# The work is all inside main(), which is called on the last line: a download cut short does nothing.

main() {
  set -euo pipefail
  local repo="${FB_REPO:-EpicGazel/frame-battery}" ref="${FB_REF:-main}" url="" dest="" yes=0 dry=0 uninstall=0 latest=0
  local sudo_cmd="${FB_SUDO-sudo}" extra=()
  say() { echo "==> $*"; }
  die() { echo "get.sh: $*" >&2; exit 1; }
  usage() {
    cat <<'USAGE'
frame-battery one-line installer (run as your normal user).
  --ref REF          tag, branch or commit to install (default: main; pin a release tag)
  --repo OWNER/NAME  the GitHub repository
  --dest DIR         plugin folder (default: ~/framey/plugins/battery, else ~/.local/share/frame-battery)
  --yes, -y          do not ask for confirmation
  --dry-run          show the plan and change nothing
  --latest           install the newest release tag instead of main
  --uninstall        remove the limiter and the folder this script installed
  --archive-url URL  download this zip instead of the GitHub archive
  -- ARGS...         passed on to install.sh (or uninstall.sh), for example --adopt
USAGE
  }

  while [ $# -gt 0 ]; do
    case "$1" in
      --repo) repo="${2:?--repo needs OWNER/NAME}"; shift ;;
      --ref) ref="${2:?--ref needs a tag, branch or commit}"; shift ;;
      --dest) dest="${2:?--dest needs a directory}"; shift ;;
      --archive-url) url="${2:?--archive-url needs a URL}"; shift ;;
      --yes|-y) yes=1 ;;
      --dry-run) dry=1 ;;
      --latest) latest=1 ;;
      --uninstall) uninstall=1 ;;
      -h|--help) usage; return 0 ;;
      --) shift; extra=("$@"); break ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
  done

  [ "$(id -u)" -ne 0 ] || die "run this as your normal user, not root; it asks for sudo itself when needed"
  command -v python3 >/dev/null || die "python3 is needed"
  local user home sudo_arr=()
  user="$(id -un)"; home="${HOME:?HOME is not set}"
  [ -z "$sudo_cmd" ] || read -r -a sudo_arr <<<"$sudo_cmd"
  if [ -z "$dest" ]; then
    if [ -d "$home/framey/plugins" ]; then dest="$home/framey/plugins/battery"; else dest="$home/.local/share/frame-battery"; fi
  fi
  [[ "$dest" =~ ^/[A-Za-z0-9_./-]+$ ]] || die "unsupported characters in the destination path: $dest"
  [ ! -L "$dest" ] || die "$dest is a link (to $(readlink "$dest")). Framey and this script refuse to replace a link: run ./link-plugin.sh --unlink from that project, or choose another --dest"

  if [ "$uninstall" -eq 1 ]; then
    [ -f "$dest/uninstall.sh" ] || die "nothing installed at $dest (use --dest if it is somewhere else)"
    say "uninstalling: sudo bash $dest/uninstall.sh"
    [ "$dry" -eq 0 ] || { echo "    (dry run: nothing changed)"; return 0; }
    "${sudo_arr[@]}" bash "$dest/uninstall.sh" --user "$user" --home "$home" "${extra[@]}"
    if [ -f "$dest/.frame-battery-get" ]; then rm -rf "$dest"; say "removed $dest"; else say "left $dest in place (it was not installed by get.sh)"; fi
    return 0
  fi

  local url_given="$url"
  if [ "$latest" -eq 1 ] && [ -n "$url" ]; then ref="latest"; fi
  if [ -z "$url" ]; then
    [[ "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "the repository must look like OWNER/NAME, not: $repo"
    case "$repo" in OWNER/*) die "this copy still has the placeholder repository name (OWNER). Pass --repo owner/name, or run ./set-repo.sh owner/name" ;; esac
    if [ "$latest" -eq 1 ]; then
      if [ -n "${FB_LATEST_REF:-}" ]; then
        ref="$FB_LATEST_REF"
      else
        ref="$(curl -fsSL --max-time 10 "https://api.github.com/repos/$repo/releases/latest" 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin).get("tag_name",""))' 2>/dev/null || true)"
        [ -n "$ref" ] || die "could not resolve the latest release of $repo"
      fi
    fi
    [[ "$ref" =~ ^[A-Za-z0-9._/-]+$ ]] && [[ "$ref" != *..* ]] || die "unsupported characters in --ref: $ref"
    url="https://github.com/$repo/archive/$ref.zip"
  fi

  local what src
  if [ -n "$url_given" ]; then what="from $url"; src="$url"; else what="$ref"; src="github.com/$repo, $ref"; fi
  say "frame-battery installer"
  echo "    version:   $src"
  echo "    files go:  $dest"
  echo "    then runs: ${sudo_cmd:+$sudo_cmd }bash $dest/install.sh --user $user ${extra[*]:-}"
  echo "               (this installs the charge limiter service; it asks for your sudo password)"
  echo "    The limiter pauses charging at the level you choose. Read the project's README first if unsure."
  [ "$dry" -eq 0 ] || { echo "    (dry run: nothing downloaded or changed)"; return 0; }

  if [ "$yes" -eq 0 ]; then
    local ans=""
    : </dev/tty 2>/dev/null || die "there is no terminal to ask on; run again with --yes"
    printf 'Install frame-battery (%s)? [y/N] ' "$what" >&2
    read -r ans </dev/tty || ans=""
    case "$ans" in y|Y|yes|YES) ;; *) echo "cancelled, nothing was changed" >&2; return 1 ;; esac
  fi

  command -v curl >/dev/null || die "curl is needed"
  local tmp stage
  tmp="$(mktemp -d)"
  stage="$(dirname "$dest")/.frame-battery-stage-$$"
  trap "rm -rf '$tmp' '$stage'" EXIT          # expanded now: main's variables are gone when the trap runs

  say "downloading frame-battery ($what)"
  local opts=(-fsSL --max-time 120 --max-filesize 5000000)
  case "$url" in https://*) opts+=(--proto '=https' --proto-redir '=https' --tlsv1.2) ;; esac
  curl "${opts[@]}" -o "$tmp/src.zip" "$url" </dev/null || die "download failed: $url"

  say "unpacking and keeping only the files meant for the headset"
  python3 - "$tmp" "$tmp/stage" "$url" "$repo" "$ref" </dev/null <<'PY' || die "the download is not a usable frame-battery archive (see above)"
import json, os, subprocess, sys, time, zipfile
tmp, stage, url, repo, ref = sys.argv[1:6]
def unsafe(n):
    return n.startswith("/") or "\\" in n or ".." in n.split("/")
def extract(zpath, out, limit=20_000_000):
    z = zipfile.ZipFile(zpath)
    names = [i.filename for i in z.infolist()]
    if any(unsafe(n) for n in names) or sum(i.file_size for i in z.infolist()) > limit or len(names) > 500:
        sys.exit("the archive has unsafe paths or is too big")
    z.extractall(out)
    return z
try:
    z = extract(os.path.join(tmp, "src.zip"), os.path.join(tmp, "src"))
except zipfile.BadZipFile:
    sys.exit("not a zip file")
tops = {n.split("/")[0] for n in z.namelist() if n}
if len(tops) != 1:
    sys.exit("expected a single top folder in the archive")
top = os.path.join(tmp, "src", tops.pop())
for need in ("plugin.json", "make-zip.py", "install.sh", "root/limiter.py"):
    if not os.path.exists(os.path.join(top, need)):
        sys.exit("the archive does not look like frame-battery (missing %s)" % need)
r = subprocess.run([sys.executable, os.path.join(top, "make-zip.py"), "--out", os.path.join(tmp, "dist")], capture_output=True, text=True)
if r.returncode:
    sys.exit("building the plugin zip failed: " + (r.stderr or r.stdout).strip())
zips = [f for f in os.listdir(os.path.join(tmp, "dist")) if f.endswith(".zip")]
extract(os.path.join(tmp, "dist", zips[0]), stage)
for rel in ("install.sh", "uninstall.sh", "link-plugin.sh", "root/limiter.py"):
    os.chmod(os.path.join(stage, rel), 0o755)
with open(os.path.join(stage, ".frame-battery-get"), "w") as f:
    json.dump({"repo": repo, "ref": ref, "url": url, "installed": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, f)
PY

  say "placing the plugin at $dest"
  mkdir -p "$(dirname "$dest")"
  cp -R "$tmp/stage" "$stage"
  if [ -e "$dest" ]; then mv "$dest" "$dest.old-$$"; fi
  mv "$stage" "$dest"
  rm -rf "$dest.old-$$"

  say "installing the limiter (asks for your sudo password)"
  local rc=0
  "${sudo_arr[@]}" bash "$dest/install.sh" --user "$user" --home "$home" "${extra[@]}" || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "get.sh: the limiter install failed (exit $rc). The plugin files are at $dest. After fixing the cause, retry with: sudo bash $dest/install.sh" >&2
    return "$rc"
  fi
  say "done. Open Framey's Settings tab and tap Reload modules. To remove it later: curl -fsSL https://github.com/$repo/raw/main/get.sh | bash -s -- --uninstall"
}

main "$@"
