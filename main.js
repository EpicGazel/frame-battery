// SPDX-License-Identifier: GPL-2.0-only
/* Battery Limit: the Framey page. Plain ES5 on purpose (var and function only), so it also runs in small test engines. */
Framey.register({
  name: "Battery Limit",
  short: "Battery",
  render: function (box) {
    var el = Framey.el;
    var button = Framey.button;
    var PAUSE_MIN = 50, PAUSE_MAX = 100, RESUME_MIN = 40, GAP = 5, STEP = 5;
    var GREEN = "#4cc38a", ORANGE = "#ffb454", RED = "#ff8a8a", GREY = "#8a8aa0", BLUE = "#5585ff", TILE = "#2a2a3a", DARK = "#101018";
    var st = null;
    var want = null;
    var dirty = false;
    var editRev = 0;
    var sending = false;
    var showDetails = false;
    var sendTimer = 0;
    var pollTimer = 0;

    function two(n) { return n < 10 ? "0" + n : "" + n; }
    function dur(s) {
      if (!(s > 0) || s > 172800) return "--";
      var h = Math.floor(s / 3600);
      var m = Math.floor((s % 3600) / 60);
      return h ? h + "h " + two(m) + "m" : m + "m";
    }
    function clock(s) { return Math.floor(s / 60) + ":" + two(s % 60); }
    function bounds(k, w) {
      return k === "pause" ? [Math.max(PAUSE_MIN, w.resume + GAP), PAUSE_MAX] : [RESUME_MIN, w.pause - GAP];
    }
    // The arrows snap to the next multiple of 5 in their direction; null means that step is not allowed.
    function target(k, dir, w) {
      var v = w[k];
      var t = dir > 0 ? Math.floor(v / STEP) * STEP + STEP : Math.ceil(v / STEP) * STEP - STEP;
      var bd = bounds(k, w);
      return t < bd[0] || t > bd[1] ? null : t;
    }
    // What Steam shows for a gauge reading (same integer maths as backend.py steam_of): gauge * 100 / 90 rounded down, 91 and up is 100.
    function steamOf(g) { var t = g * 100; return t > 9089 ? 100 : Math.floor(t / 90); }
    function shorten(line) { return line.replace(/^\d{4}-\d{2}-\d{2}T(\d{2}:\d{2}:\d{2})\S* /, "$1 "); }

    // [label, background, text colour, tappable]
    var TOGGLE = {
      charging: ["Charging - tap to pause", GREEN, DARK, true],
      off: ["Charging - tap to pause", GREEN, DARK, true],
      paused: ["Limiter paused - tap to hold", ORANGE, DARK, true],
      hold_pause: ["Pause held - tap to release", ORANGE, DARK, true],
      device_paused: ["Paused by the device", TILE, GREY, false],
      unplugged: ["Unplugged", TILE, GREY, false],
      error: ["Unavailable", TILE, GREY, false]
    };

    var banner = el("font-size:18px;color:" + RED + ";margin-bottom:8px");
    var big = el("font-size:56px;font-weight:700;line-height:1.1", "--%");
    var steam = el("font-size:22px;color:" + GREY, "");
    steam.dataset.k = "steam";
    var headline = el("display:flex;align-items:baseline;gap:14px");
    headline.append(big, steam);
    var sentence = el("font-size:21px;margin:2px 0 4px");
    sentence.dataset.k = "sentence";
    var hint = el("font-size:17px;color:" + GREY + ";margin-bottom:6px");

    var toggle = button("--", "height:72px;font-size:23px;margin-bottom:8px", function () { onToggle(); });
    toggle.dataset.k = "toggle";
    var master = button("--", "height:60px;font-size:22px;margin-bottom:10px", function () { onMaster(); });
    master.dataset.k = "enabled";

    var spin = {};
    function spinner(k, label) {
      var row = el("display:flex;align-items:center;gap:8px;margin-bottom:10px");
      var down = button("\u25BC", "width:84px;height:64px;font-size:26px", function () { nudge(k, -1); });
      var up = button("\u25B2", "width:84px;height:64px;font-size:26px", function () { nudge(k, 1); });
      var val = el("text-align:center;font-size:28px;font-weight:700", "--");
      var sub = el("text-align:center;font-size:14px;color:" + GREY + ";min-height:18px", "");
      var col = el("width:116px");
      col.append(val, sub);
      down.dataset.k = k + "-down";
      up.dataset.k = k + "-up";
      val.dataset.k = k + "-val";
      sub.dataset.k = k + "-steam";
      row.append(el("flex:1;font-size:20px", label), down, col, up);
      spin[k] = { down: down, up: up, val: val, sub: sub };
      return row;
    }
    var pauseRow = spinner("pause", "Pause at");
    var resumeRow = spinner("resume", "Resume at");

    var info = el("margin:2px 0 8px");
    info.dataset.k = "info";
    var rows = {};
    function infoRow(key, label) {
      var row = el("display:flex;justify-content:space-between;font-size:19px;padding:2px 0");
      var v = el("color:#fff", "--");
      v.dataset.k = key;
      row.append(el("color:" + GREY, label), v);
      info.append(row);
      rows[key] = v;
    }
    infoRow("power", "Power");
    infoRow("time", "Time");
    infoRow("temp", "Temperature");
    infoRow("health", "Health");

    var more = button("Details", "height:46px;font-size:18px;margin-bottom:8px", function () { showDetails = !showDetails; paint(); });
    more.dataset.k = "details";
    var raw = el("white-space:pre-wrap");
    raw.dataset.k = "raw";
    var logbox = el("font-size:15px;white-space:pre-wrap;word-break:break-word");
    logbox.dataset.k = "log";
    var detail = el("font-size:16px;color:" + GREY + ";display:none;margin-bottom:8px");
    detail.dataset.k = "detail";
    var note = el("margin-bottom:10px", "Percentages here are the battery's own reading. Steam rescales it (x10/9, capped at 100), so 90% and up all show as 100% in Steam.");
    note.dataset.k = "note";
    detail.append(note, raw, el("font-size:16px;color:#fff;margin:10px 0 2px", "Recent activity"), logbox);

    box.append(banner, headline, sentence, hint, toggle, master, pauseRow, resumeRow, info, more, detail);

    function levels() { return want || (st && { pause: st.cfg.pause, resume: st.cfg.resume }) || { pause: 90, resume: 85 }; }

    function paint() {
      if (!st) return;
      var s = st;
      var w = levels();
      banner.textContent = s.problem || (s.ok ? "" : "Limiter status unavailable");
      big.textContent = (s.cap === null ? "--" : s.cap) + "%";
      steam.textContent = s.steam ? "(Steam " + s.steam.pct + "%)" : "";
      var held = s.mode === "paused" || s.mode === "hold_pause" || s.mode === "device_paused";
      big.style.color = held ? ORANGE : s.mode === "charging" ? GREEN : "#fff";
      var a = s.applied || s.cfg;
      var text;
      if (s.mode === "unplugged") text = "Not plugged in. Limiter idle.";
      else if (s.mode === "hold_pause") text = "Held: charging paused";
      else if (s.mode === "device_paused") text = "Paused by the device. Left alone.";
      else if (s.mode === "off") text = "Limiter off. Normal charging.";
      else if (s.mode === "paused") text = "Paused. Resumes at " + a.resume + "%";
      else if (s.mode === "error") text = "Cannot read the battery";
      else text = "Charging. Pauses at " + a.pause + "%";
      sentence.textContent = text;
      var parts = [];
      parts.push(s.online ? "Plugged in" + (s.src && s.src.mv !== null && s.src.ma !== null ? "  " + (s.src.mv / 1000).toFixed(2) + " V  " + (s.src.ma / 1000).toFixed(2) + " A" : "") : "On battery");
      if (s.hold && s.hold.release_in_s !== null && s.hold.release_in_s !== undefined) parts.push("hold ends in " + clock(s.hold.release_in_s));
      if ((s.ok && s.pending) || dirty) parts.push("applying...");
      hint.textContent = parts.join("  |  ");

      var label = TOGGLE[s.mode] || TOGGLE.error;
      toggle.textContent = label[0];
      toggle.style.background = label[1];
      toggle.style.color = label[2];
      toggle.style.opacity = label[3] ? "1" : "0.55";
      master.textContent = s.cfg.enabled ? "Limiter ON - tap to turn off" : "Limiter OFF - tap to turn on";
      master.style.background = s.cfg.enabled ? BLUE : TILE;
      master.style.color = s.cfg.enabled ? "#fff" : GREY;
      ["pause", "resume"].forEach(function (k) {
        spin[k].val.textContent = w[k] + "%";
        spin[k].sub.textContent = s.steam && s.steam.ok ? "(Steam " + steamOf(w[k]) + "%)" : "";
        spin[k].down.style.opacity = target(k, -1, w) === null ? "0.35" : "1";
        spin[k].up.style.opacity = target(k, 1, w) === null ? "0.35" : "1";
      });

      var b = s.bat;
      rows.power.textContent = b.w === null ? "--" : Math.abs(b.w) < 0.05 ? "0.0 W" : (b.w > 0 ? "+" : "-") + Math.abs(b.w).toFixed(1) + " W";
      rows.time.textContent = held ? "--" : b.w !== null && b.w >= 0 && s.online ? "full in " + dur(b.to_full_s) : "empty in " + dur(b.to_empty_s);
      rows.temp.textContent = b.temp_c === null ? "--" : b.temp_c.toFixed(1) + " C";
      rows.health.textContent = (b.health || "--") + (b.cycles === null ? "" : ", " + b.cycles + " cycles");

      more.textContent = showDetails ? "Hide details" : "Details";
      detail.style.display = showDetails ? "block" : "none";
      var adapter = s.src && s.src.neg_mv !== null && s.src.neg_mv !== undefined ? "Adapter agreed " + (s.src.neg_mv / 1000).toFixed(2) + " V up to " + (s.src.neg_ma / 1000).toFixed(2) + " A" : "Adapter: not negotiated";
      var measured = s.src && s.src.mv !== null && s.src.ma !== null;
      var inw = measured ? "\nInput " + (s.src.mv / 1000).toFixed(2) + " V, " + (s.src.ma / 1000).toFixed(2) + " A = " + (s.src.mv * s.src.ma / 1e6).toFixed(1) + " W" : "";
      raw.textContent = adapter + inw + "\nBattery " + (b.mv === null ? "--" : b.mv) + " mV, " + (b.ma === null ? "--" : b.ma) + " mA, " + (b.status || "--") +
        "\nCharger " + (s.chg.status || "--") + ", " + (s.chg.type || "--") + "\nFlags pause " + s.chg.pause + ", enable " + s.chg.enable +
        "\nLimiter " + (s.limiter || "not running");
      logbox.textContent = s.log && s.log.length ? s.log.map(shorten).join("\n") : "No activity yet";
    }

    function toast(t) { Framey.toast(t, 3500); }

    function refresh() {
      return Framey.call("battery", "state").then(function (s) {
        if (!box.isConnected) return;
        if (!s || s.error) { toast("Battery: " + ((s && s.error) || "no reply")); return; }
        st = s;
        if (!dirty) want = { pause: s.cfg.pause, resume: s.cfg.resume };
        paint();
      });
    }

    function send(method, arg) {
      var rev = editRev;
      sending = true;
      return Framey.call("battery", method, arg).then(function (r) {
        sending = false;
        if (rev === editRev) {
          dirty = false;
          want = null;
        }
        if (!r || r.error) toast((r && r.error) || "Request failed");
        return refresh();
      });
    }

    function nudge(k, dir) {
      if (!st) return;
      var w = levels();
      var t = target(k, dir, w);
      if (t === null) return;
      want = { pause: w.pause, resume: w.resume };
      want[k] = t;
      dirty = true;
      editRev += 1;
      clearTimeout(sendTimer);
      sendTimer = setTimeout(function () { send("set", { pause: want.pause, resume: want.resume }); }, 600);
      paint();
    }

    function onToggle() {
      if (!st || !(TOGGLE[st.mode] || TOGGLE.error)[3]) return;
      send("hold", st.mode === "hold_pause" ? "auto" : "pause");
    }

    function onMaster() {
      if (!st) return;
      send("set", { enabled: !st.cfg.enabled });
    }

    function tick() {
      if (!box.isConnected) {
        clearInterval(pollTimer);
        clearTimeout(sendTimer);
        return;
      }
      if (box.offsetParent === null || document.hidden || sending || dirty) return;
      refresh();
    }

    pollTimer = setInterval(tick, 4000);
    refresh();
  }
});
