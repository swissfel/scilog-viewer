// "Post to …" in the editor (jsdom, with a stand-in for CKEditor): another logbook chosen,
// writing switched on there after asking, a copy kept here, shared -- one request to the
// server -- and the links shown afterwards. Run by tests/test_postto.py (skipped without
// node or jsdom).
import fs from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const DIR = fileURLToPath(new URL("../scilog_viewer/static", import.meta.url));
const html = fs.readFileSync(`${DIR}/index.html`, "utf8").replace(/<script[\s\S]*?<\/script>/g, "");

const post = (id, i, extra = {}) => {
  const t = Date.UTC(2026, 10, 1 + i, 9) / 1000;
  return { id, t, author: "ann@psi.ch", tags: [], html: `<p>Post ${id}</p>`, text: `Post ${id}`, title: `Post ${id}`,
    comments: [], quote: null, edited: false, shared: false, inserted: false, can_edit: true, can_delete: true, groups: [],
    created: new Date(t * 1000).toISOString(), updated: new Date(t * 1000).toISOString(), editor: "", written: t, order: null, expires: 0, ...extra };
};
const POSTS = [post("p0", 0), post("p1", 1)];

const me = { identity: "Ann <ann@psi.ch>", email: "ann@psi.ch", writes: true, why_not: "", write_logbooks: ["L1"] };
const sent = [];
async function fakeFetch(url, init = {}) {
  const u = new URL(url, "http://local/");
  const json = (o) => ({ ok: true, status: 200, json: async () => o });
  const body = init.body ? JSON.parse(init.body) : null;
  if (init.method && init.method !== "GET") sent.push({ path: u.pathname, body });
  if (u.pathname === "/api/token") return json({ ok: true, who: "ann@psi.ch", until: "2030-01-01" });
  if (u.pathname === "/api/me") return json(me);
  if (u.pathname === "/api/logbooks") return json({ logbooks: [{ id: "L1", name: "One" }, { id: "L2", name: "Two", pgroup: "p2" }] });
  if (u.pathname === "/api/tasks") return json({ tasks: [] });
  if (u.pathname === "/api/views") return json({ views: [] });
  if (u.pathname === "/api/prefs" || u.pathname === "/api/prefs/view") return json({ last_view: {} });
  if (u.pathname === "/api/write-logbook") { me.write_logbooks = [...me.write_logbooks, body.logbook]; return json(me); }
  if (u.pathname === "/api/save-to") {
    return json({ post: post("N2", 9, { shared: body.share, html: body.html }), copy: body.also_in ? post("C1", 9, { shared: body.share, html: body.html }) : null });
  }
  if (u.pathname === "/api/posts") {
    if (u.searchParams.get("since")) return json({ posts: [], removed: [], since: "now" });
    return json({ posts: POSTS, removed: [], since: "now", from: POSTS[0].created, whole: true });
  }
  throw new Error(`no stub for ${u.pathname}`);
}

const dom = new JSDOM(html, { pretendToBeVisual: true, runScripts: "outside-only", url: "http://local/" });
const w = dom.window;
class Watcher { constructor(cb) { this.cb = cb; } observe() {} unobserve() {} disconnect() {} }
w.IntersectionObserver = Watcher;
w.ResizeObserver = Watcher;
w.fetch = fakeFetch;
w.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} });
w.Element.prototype.scrollIntoView = function () {};
w.Element.prototype.scrollTo = function () {};
w.HTMLElement.prototype.focus = function () {};
w.HTMLDialogElement.prototype.show = function () { this.open = true; };
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")); };
const asked = [];
w.confirm = (q) => { asked.push(q); return true; };
// CKEditor stands in: what openEditor and save() use of it
let written = "<p>to the other logbook</p>";
w.CKEDITOR = { ClassicEditor: { create: async () => ({
  plugins: { get: () => ({}) }, model: { document: { on() {} } }, editing: { view: { focus() {} } },
  getData: () => written, destroy() {},
}) } };
const files = ["app.js", "editor.js", "map.js", "views.js", "pin.js", "headings.js", "postmenu.js", "tasks.js", "rail.js", "offline.js"];
const src = files.map((n) => fs.readFileSync(`${DIR}/${n}`, "utf8").replace(/\nmain\(\);\s*$/, "\n")).join("\n")
  + "\nObject.assign(window, { main, state, openLogbook, newPost });\n";
try { w.eval(src); } catch (e) { console.log(`FAIL loading the page: ${e.message}\n${e.stack}`); process.exit(1); }

let fails = 0;
const ok = (name, cond, extra = "") => { console.log(`${cond ? "ok  " : "FAIL"} ${name}${cond ? "" : "  -- " + extra}`); if (!cond) fails++; };
const $ = (sel) => w.document.querySelector(sel);
const all = (sel) => [...w.document.querySelectorAll(sel)];
const until = async (cond, ms = 3000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (cond()) return true; await new Promise((r) => setTimeout(r, 10)); }
  return false;
};
const saveButton = () => $("#editor-dialog .ed-foot button.primary");

await w.main();
await w.openLogbook("L1");
w.newPost();
ok("the editor opens with a Post to … button", await until(() => $("#editor-dialog .ed-to-btn")), $("#editor-dialog")?.outerHTML?.slice(0, 200));
await until(() => saveButton()?.onclick);   // the editor is ready
ok("the panel is closed at first", $("#editor-dialog .ed-to").hidden);
$("#editor-dialog .ed-to-btn").click();
ok("it opens the panel, this logbook chosen", !$("#editor-dialog .ed-to").hidden && /One/.test($(".ed-to-pick").textContent), $(".ed-to-pick")?.textContent);
const [copyBox, shareBox] = all("#editor-dialog .ed-to input[type=checkbox]");
ok("a copy here makes no sense while posting here", copyBox.disabled);
$(".ed-to-pick").click();
const two = await until(() => all(".vw-choose li").some((li) => /Two/.test(li.textContent)));
ok("the logbooks to choose from, saying where writing is not on", two && /writing not on yet/.test(all(".vw-choose li").find((li) => /Two/.test(li.textContent)).textContent));
all(".vw-choose li").find((li) => /Two/.test(li.textContent)).click();
ok("the button says where it goes", saveButton().textContent === "Post to Two", saveButton().textContent);
const [copy2, share2] = all("#editor-dialog .ed-to input[type=checkbox]");
ok("a copy here is offered, and on", !copy2.disabled && copy2.checked);
share2.click();
saveButton().click();
ok("the editor closes once posted", await until(() => !$("#editor-dialog")), sent.map((s) => s.path).join(" "));
ok("writing there was asked for first", asked.length === 1 && /Allow writing to "Two"/.test(asked[0]) && sent[0]?.path === "/api/write-logbook", JSON.stringify(sent[0]));
const req = sent.find((s) => s.path === "/api/save-to")?.body;
ok("one request: there, a copy here, shared", req && req.target === "L2" && req.also_in === "L1" && req.share === true && req.edit_days === 30 && req.html === written, JSON.stringify(req));
ok("nothing went through the plain save", !sent.some((s) => s.path === "/api/save"));
ok("the copy here is in the flow", await until(() => $("#p-C1")), all("#flow .post").map((p) => p.id).join(" "));
ok("the links are shown", $("#posted-dialog")?.open && /Posted to Two, with a copy here/.test($("#posted-dialog .ed-head").textContent));
const links = all("#posted-dialog .pd-link").map((i) => i.value);
ok("SciLog's link, to the logbook it went to", /scilog\.psi\.ch\/logbooks\/L2\/dashboard/.test(links[0]), links[0]);
ok("the viewer's link to the post itself", links[1] === "http://local/#lb=L2&post=N2", links[1]);
ok("and to the copy here", links[2] === "http://local/#lb=L1&post=C1", links[2]);

// a plain post, panel closed: the usual save, nothing else
$("#posted-dialog .ed-head button").click();
written = "<p>just here</p>";
w.newPost();
await until(() => $("#editor-dialog .ed-to-btn") && saveButton()?.onclick);
const before = sent.length;
saveButton().click();
await until(() => sent.length > before);
ok("without the panel, a post is saved as always", sent.at(-1).path === "/api/save" && sent.at(-1).body.logbook === "L1", JSON.stringify(sent.at(-1)));

process.exit(fails ? 1 : 0);
