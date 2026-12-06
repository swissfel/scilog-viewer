// Put into every plot's document (the server, the service worker, or app.js inside SciLog's page add it).
// A picture clicked in the plot is shown in the viewer's own lightbox -- sent up as a message, since the
// frame has no origin of its own to do more -- or, in a tab of its own where nobody answers, in a zoomable
// overlay of the frame's own: pinch or wheel to zoom, drag to move; a click, the x or Escape close it.
(function () {
  "use strict";
  var host = !!window.SCILOG_VIEWER_HOST;   // set by plot-frame.html; elsewhere the viewer says so in a message
  addEventListener("message", function (e) { if (e.source === parent && e.data === "scilog-viewer:host") host = true; });
  var css = document.createElement("style");
  css.textContent = "img{cursor:zoom-in}#svz{position:fixed;inset:0;z-index:2147483647;background:rgba(0,0,0,.85);" +
    "display:flex;align-items:center;justify-content:center;overflow:hidden;touch-action:none;cursor:zoom-out}" +
    "#svz img{max-width:96vw;max-height:96vh;transform-origin:center;cursor:inherit}" +
    "#svz button{position:absolute;top:10px;right:10px;width:40px;height:40px;border:0;border-radius:50%;" +
    "background:rgba(0,0,0,.6);color:#fff;font-size:20px;cursor:pointer}";
  (document.head || document.documentElement).appendChild(css);
  function own(src) {
    var box = document.createElement("div"), im = new Image(), x = document.createElement("button");
    box.id = "svz"; im.src = src; im.draggable = false; x.textContent = "✕"; x.title = "Close";
    box.appendChild(im); box.appendChild(x);
    var s = 1, tx = 0, ty = 0, pts = {}, from = null, moved = false;
    var draw = function () { if (s <= 1.001) { s = 1; tx = ty = 0; } im.style.transform = "translate(" + tx + "px," + ty + "px) scale(" + s + ")"; };
    var at = function () {
      var r = box.getBoundingClientRect(), k = Object.keys(pts), cx = 0, cy = 0;
      k.forEach(function (i) { cx += pts[i].x; cy += pts[i].y; });
      return { x: cx / k.length - r.left - r.width / 2, y: cy / k.length - r.top - r.height / 2,
               d: k.length > 1 ? Math.hypot(pts[k[0]].x - pts[k[1]].x, pts[k[0]].y - pts[k[1]].y) : 0 };
    };
    var begin = function () { from = { m: at(), s: s, tx: tx, ty: ty }; };
    var close = function () { box.remove(); removeEventListener("keydown", key, true); };
    var key = function (e) { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    box.addEventListener("pointerdown", function (e) {
      if (e.target === x) return;
      e.preventDefault();
      if (!Object.keys(pts).length) moved = false;
      box.setPointerCapture(e.pointerId);
      pts[e.pointerId] = { x: e.clientX, y: e.clientY };
      begin();
    });
    box.addEventListener("pointermove", function (e) {
      if (!pts[e.pointerId] || !from) return;
      pts[e.pointerId] = { x: e.clientX, y: e.clientY };
      var m = at(), n = from.s;
      if (from.m.d > 20 && m.d > 20) n = Math.min(Math.max(from.s * m.d / from.m.d, 1), 8);
      if (Math.hypot(m.x - from.m.x, m.y - from.m.y) > 8 || Math.abs(n - from.s) > .01) moved = true;
      s = n; tx = m.x - n / from.s * (from.m.x - from.tx); ty = m.y - n / from.s * (from.m.y - from.ty);
      draw();
    });
    var lift = function (e) {
      if (!pts[e.pointerId]) return;
      delete pts[e.pointerId];
      if (Object.keys(pts).length) { begin(); return; }
      from = null;
      if (!moved) close();
    };
    box.addEventListener("pointerup", lift);
    box.addEventListener("pointercancel", lift);
    box.addEventListener("wheel", function (e) {
      e.preventDefault();
      var r = box.getBoundingClientRect(), fx = e.clientX - r.left - r.width / 2, fy = e.clientY - r.top - r.height / 2;
      var n = Math.min(Math.max(s * Math.exp(-e.deltaY / 400), 1), 8);
      tx = fx - n / s * (fx - tx); ty = fy - n / s * (fy - ty); s = n;
      draw();
    }, { passive: false });
    x.addEventListener("click", close);
    addEventListener("keydown", key, true);
    document.body.appendChild(box);
  }
  document.addEventListener("click", function (e) {
    var img = e.target && e.target.closest ? e.target.closest("img") : null;
    if (!img || img.closest("a, #svz")) return;
    var src = img.currentSrc || img.src;
    e.preventDefault();
    if (host && /^(data:image\/|https?:)/i.test(src)) parent.postMessage({ scilogViewerImage: src }, "*");
    else own(src);
  }, true);
})();
