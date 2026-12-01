# SPDX-License-Identifier: GPL-2.0-only
"""Run ES5 JavaScript with the Duktape library already on SteamOS (via ctypes). Used to test main.js without a browser."""
import ctypes
import ctypes.util

P = ctypes.c_void_p
FLAGS = (1 << 3) | (1 << 7) | (1 << 9) | (1 << 10) | (1 << 11)  # eval, safe, no source, strlen, no filename


def available():
    for name in ("libduktape.so.207", "libduktape.so", ctypes.util.find_library("duktape")):
        if name:
            try:
                ctypes.CDLL(name)
                return True
            except OSError:
                pass
    return False


class JSError(Exception):
    pass


class Duk:
    def __init__(self):
        lib = None
        for name in ("libduktape.so.207", "libduktape.so", ctypes.util.find_library("duktape")):
            if name:
                try:
                    lib = ctypes.CDLL(name)
                    break
                except OSError:
                    continue
        if lib is None:
            raise RuntimeError("no Duktape library found")
        self.d = lib
        lib.duk_create_heap.restype = P
        lib.duk_create_heap.argtypes = [P] * 5
        lib.duk_eval_raw.argtypes = [P, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint]
        lib.duk_eval_raw.restype = ctypes.c_int
        lib.duk_safe_to_lstring.restype = ctypes.c_char_p
        lib.duk_safe_to_lstring.argtypes = [P, ctypes.c_int, P]
        lib.duk_pop.argtypes = [P]
        lib.duk_destroy_heap.argtypes = [P]
        self.ctx = lib.duk_create_heap(None, None, None, None, None)

    def eval(self, src):
        rc = self.d.duk_eval_raw(self.ctx, src.encode("utf-8"), 0, FLAGS)
        out = self.d.duk_safe_to_lstring(self.ctx, -1, None)
        text = out.decode("utf-8") if out is not None else ""
        self.d.duk_pop(self.ctx)
        if rc != 0:
            raise JSError(text)
        return text

    def json(self, src):
        return __import__("json").loads(self.eval("JSON.stringify(" + src + ")"))

    def close(self):
        if self.ctx:
            self.d.duk_destroy_heap(self.ctx)
            self.ctx = None
