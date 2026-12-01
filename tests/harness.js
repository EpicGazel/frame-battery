// SPDX-License-Identifier: GPL-2.0-only
/* A minimal fake DOM, Framey object and virtual clock, so main.js can run without a browser. ES5 only. */
var __defer = false, __pending = [], __calls = [], __timers = [], __toasts = [], __handlers = {}, __now = 0, __tid = 0;
function FakeNode(tag) {
  this.tag = tag; this.children = []; this.style = { cssText: "" }; this.dataset = {}; this.listeners = {};
  this._text = ""; this.isConnected = true; this.offsetParent = {}; this.value = ""; this.type = ""; this.onclick = null;
}
FakeNode.prototype.append = function () {
  for (var i = 0; i < arguments.length; i++) {
    var c = arguments[i];
    if (typeof c === "string") { var t = new FakeNode("#text"); t._text = c; c = t; }
    this.children.push(c);
  }
};
FakeNode.prototype.replaceChildren = function () { this.children = []; this.append.apply(this, arguments); };
FakeNode.prototype.addEventListener = function (n, f) { (this.listeners[n] = this.listeners[n] || []).push(f); };
FakeNode.prototype.focus = function () { this.focused = true; };
Object.defineProperty(FakeNode.prototype, "textContent", {
  get: function () { var s = this._text; for (var i = 0; i < this.children.length; i++) s += this.children[i].textContent; return s; },
  set: function (v) { this._text = String(v); this.children = []; }
});
var document = { hidden: false, createElement: function (t) { return new FakeNode(t); } };
var sessionStorage = {};
function setTimeout(fn, ms) { __timers.push({ id: ++__tid, fn: fn, at: __now + (ms || 0), every: 0 }); return __tid; }
function setInterval(fn, ms) { __timers.push({ id: ++__tid, fn: fn, at: __now + ms, every: ms }); return __tid; }
function clearTimeout(id) { __timers = __timers.filter(function (t) { return t.id !== id; }); }
var clearInterval = clearTimeout;
function __advance(ms) {
  var end = __now + ms;
  for (;;) {
    var next = null;
    for (var i = 0; i < __timers.length; i++) if (__timers[i].at <= end && (!next || __timers[i].at < next.at)) next = __timers[i];
    if (!next) break;
    __now = next.at;
    if (next.every) next.at += next.every; else clearTimeout(next.id);
    next.fn();
  }
  __now = end;
}
var Framey = {
  _meta: { id: "battery", name: "Battery Limit", short: "Battery" },
  plugins: [],
  register: function (p) { Framey.plugins.push(p); },
  el: function (css, text) { var n = new FakeNode("div"); n.dataset.fy = ""; n.style.cssText = css; if (text !== undefined) n.textContent = text; return n; },
  button: function (text, css, fn) { var n = Framey.el("justify-content:center;" + css, text); n.onclick = fn; return n; },
  toast: function (t) { __toasts.push(t); },
  call: function (plugin, method, arg) {
    __calls.push({ plugin: plugin, method: method, arg: arg === undefined ? null : arg });
    var h = __handlers[method];
    var r = typeof h === "function" ? h(arg) : h;
    if (__defer) return { then: function (f) { __pending.push(function () { f(r); }); return { then: function () {} }; } };
    return { then: function (f) { var out = f(r); return { then: function (g) { return g(out); } }; } };
  }
};
function __find(node, k) {
  if (node.dataset && node.dataset.k === k) return node;
  for (var i = 0; i < node.children.length; i++) { var r = __find(node.children[i], k); if (r) return r; }
  return null;
}
function __click(root, k) { var n = __find(root, k); if (!n) throw new Error("no element " + k); n.onclick(); }
function __fire(node, name, ev) { (node.listeners[name] || []).forEach(function (f) { f(ev || {}); }); }
function __callsOf(method) { return __calls.filter(function (c) { return c.method === method; }); }
function __flush() { while (__pending.length) __pending.shift()(); }
