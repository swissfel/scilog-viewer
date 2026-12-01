// SciLog's views in the page (jsdom): one chosen in the menu filters the flow by its tags, the
// choice is sent to be kept in SciLog and comes back from there on the next opening (not from
// this browser), and the views dialog puts the view shown first and says who can read each.
// Run by tests/test_views.py, which skips it where node or jsdom are missing.
import fs from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const DIR = fileURLToPath(new URL("../scilog_viewer/static", import.meta.url));
const html = fs.readFileSync(`${DIR}/index.html`, "utf8").replace(/<script[\s\S]*?<\/script>/g, "");

const ID = (n) => `68baa3c8000000000000000${n}`;
const POSTS = ["setup", "overnight", "setup", "problem", "", "good run"].map((tag, i) => {
  const t = Date.UTC(2026, 10, 1 + i, 9) / 1000;
  return { id: `p${i}`, t, author: "ann@psi.ch", tags: tag ? [tag] : [], html: `<p>Post ${i}</p>`, text: `Post ${i}`, title: `Post ${i}`,
    comments: [], quote: null, edited: false, shared: false, inserted: false, can_edit: false, can_delete: false, groups: [],
    created: new Date(t * 1000).toISOString(), updated: new Date(t * 1000).toISOString(), editor: "", written: t, order: null, expires: 0 };
});
const panel = (tags, excludeTags = [], logbooks = []) => ({ index: 0, type: "logbook", title: "Logbook", target: "L1", target_name: "One",
  tags, excludeTags, snippetType: [], logbooks, duplicates: 0, size: [4, 4], at: [0, 0] });
const view = (n, name, p, extra = {}) => ({ id: ID(n), name, description: "", owner: "ann", created: 0x68baa3c8 + n, on: "logbook",
  personal: false, template: false, read: null, panels: [p], version: `v${n}`, ...extra });
const VIEWS = [
  view(1, "Setup only", panel(["setup"]), { read: ["unx-sf_bernina_bs"] }),
  view(2, "No problems", panel([], ["problem"]), { read: ["ann"] }),
  view(3, "Wide", panel(["setup"], [], [{ id: "L2", name: "Two", readable: true }]), { on: "location" }),
];

const server = { lastView: {}, writes: [], canEdit: false, sent: [] };     // what SciLog's user-preferences would hold
const ACCESS = { me: "ann@psi.ch", logbook_read: ["unx-sf_bernina_bs"], logbook_edit: ["unx-sf_bernina_bs"], everyone: "any-authenticated-user" };
async function fakeFetch(url, init = {}) {
  const u = new URL(url, "http://local/");
  const json = (o) => ({ ok: true, status: 200, json: async () => o });
  if (u.pathname === "/api/token") return json({ ok: true, who: "ann@psi.ch", until: "2030-01-01" });
  if (u.pathname === "/api/me") return json({ identity: "Ann <ann@psi.ch>", email: "ann@psi.ch" });
  if (u.pathname === "/api/logbooks") return json({ logbooks: [{ id: "L1", name: "One" }] });
  if (u.pathname === "/api/tasks") return json({ tasks: [] });
  if (u.pathname === "/api/views") return json({ views: VIEWS, logbooks: [{ id: "L1", name: "One" }, { id: "L2", name: "Two" }], can_edit: server.canEdit, access: ACCESS });
  if (u.pathname.startsWith("/api/view/")) {
    server.sent.push({ path: u.pathname, body: JSON.parse(init.body) });
    if (u.pathname.endsWith("/first")) return json({ first: ID(1), moved: u.pathname.split("/")[3] });
    return json(VIEWS[0]);
  }
  if (u.pathname === "/api/prefs") return json({ last_view: { ...server.lastView } });
  if (u.pathname === "/api/prefs/view") {
    const b = JSON.parse(init.body);
    server.writes.push(b);
    server.lastView[b.logbook] = b.view;
    return json({ last_view: { ...server.lastView } });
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
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")); };
const files = ["app.js", "editor.js", "map.js", "views.js", "pin.js", "headings.js", "postmenu.js", "tasks.js", "rail.js", "offline.js"];
const src = files.map((n) => fs.readFileSync(`${DIR}/${n}`, "utf8").replace(/\nmain\(\);\s*$/, "\n")).join("\n")
  + "\nObject.assign(window, { main, state, openLogbook, openViewsDialog });\n";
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
const shown = () => all("#flow .post").map((p) => p.id.replace("p-", "")).join(",");
const choose = (value) => { const s = $("#view"); s.value = value; s.dispatchEvent(new w.Event("change")); };

await w.main();
await w.openLogbook("L1");
ok("SciLog's views come into the menu", await until(() => all("#view optgroup option").length === 3), all("#view option").map((o) => o.value).join(" "));
ok("each with how many posts it shows", $(`#view option[value="sv:${ID(1)}"]`).textContent === "Setup only (2)", $(`#view option[value="sv:${ID(1)}"]`)?.textContent);
ok("and the other logbooks it would add, not read here", /\+1 logbook not shown/.test($(`#view option[value="sv:${ID(3)}"]`).textContent));
ok("nothing chosen yet: all posts", shown() === "p0,p1,p2,p3,p4,p5", shown());

choose(`sv:${ID(1)}`);
ok("a view with tags shows the posts with one of them", shown() === "p0,p2", shown());
ok("the choice is sent to be kept in SciLog", server.writes.at(-1)?.view === `sv:${ID(1)}` && server.writes.at(-1)?.logbook === "L1", JSON.stringify(server.writes));
choose(`sv:${ID(2)}`);
ok("a view with hidden tags leaves those out", shown() === "p0,p1,p2,p4,p5", shown());
ok("the menu says what is shown", $("#view").title === "Showing: SciLog view “No problems”", $("#view").title);

// another computer: nothing in this browser, the choice comes from SciLog
w.localStorage.clear();
await w.openLogbook("L1");
ok("on opening again the view comes back from SciLog", w.state.view === `sv:${ID(2)}`, w.state.view);
ok("and is applied once the views are read", await until(() => shown() === "p0,p1,p2,p4,p5"), shown());

// SciLog not answering about it: this browser's copy
server.lastView = {};
w.localStorage.setItem("eco-scilog-view:L1", "tag:setup");
await w.openLogbook("L1");
ok("without SciLog's copy, this browser's", w.state.view === "tag:setup" && shown() === "p0,p2", `${w.state.view} ${shown()}`);

// the dialog: the view shown first, who can read each, one shown from there
await until(() => all("#view optgroup option").length === 3);
choose(`sv:${ID(3)}`);
await w.openViewsDialog();
const cards = all("#views-dialog .vw-card");
ok("the dialog says what is shown now", /Showing now:\s*SciLog view “Wide”/.test($("#views-dialog .vw-now").textContent), $("#views-dialog .vw-now")?.textContent);
ok("the view shown is the first card, marked", cards[0]?.id === `vw-${ID(3)}` && cards[0].classList.contains("vw-current"), cards.map((c) => c.id).join(" "));
const seen = (n) => $(`#vw-${ID(n)} .vw-badge.seen`)?.textContent;
ok("a read list SciLog gives is shown", seen(1) === "visible to unx-sf_bernina_bs", seen(1));
ok("one only you can read says so", seen(2) === "visible to you only", seen(2));
ok("without a read list, where it hangs says it", seen(3) === "visible to the whole location", seen(3));
$(`#vw-${ID(1)} .vw-show`).click();
ok("a view can be shown from the dialog", await until(() => shown() === "p0,p2") && w.state.view === `sv:${ID(1)}`, `${w.state.view} ${shown()}`);
ok("and then it comes first there", await until(() => all("#views-dialog .vw-card")[0]?.id === `vw-${ID(1)}`), all("#views-dialog .vw-card").map((c) => c.id).join(" "));
ok("and it is kept in SciLog", server.lastView.L1 === `sv:${ID(1)}`, JSON.stringify(server.lastView));

// writing on: who can see / change each view, a new view, the one SciLog opens first
server.canEdit = true;
w.confirm = () => true;
await w.openViewsDialog();
const card = (n) => $(`#vw-${ID(n)}`);
const menu = (n, kind) => card(n)?.querySelector(`select.vw-access[data-kind=${kind}]`);
ok("the first in SciLog's order is marked as the one SciLog opens", /SciLog opens this first/.test(card(1).textContent) && !/SciLog opens this first/.test(card(2).textContent));
ok("and the bar says which", /SciLog's page opens\s*“Setup only”\s*first/.test($("#views-dialog .vw-now").textContent), $("#views-dialog .vw-now").textContent);
ok("who can see it, as a menu showing what is set", menu(1, "read").value === "logbook" && menu(2, "read").value === "me", `${menu(1, "read")?.value} ${menu(2, "read")?.value}`);
ok("an older view without a list says so", menu(3, "read").value === "" && /Not set/.test(menu(3, "read").selectedOptions[0].textContent));
ok("the menus name the groups", /unx-sf_bernina_bs/.test([...menu(1, "read").options].map((o) => o.textContent).join(" ")));
menu(3, "read").value = "everyone";
menu(3, "read").dispatchEvent(new w.Event("change"));
ok("changing it asks SciLog", await until(() => server.sent.some((x) => x.path === `/api/view/${ID(3)}/access` && x.body.read === "everyone")), JSON.stringify(server.sent));
await until(() => $("#views-dialog .vw-new-btn"));
$("#views-dialog .vw-new-btn").click();
const form = $("#views-dialog .vw-newform");
ok("＋ New view opens a form", !!form);
form.querySelector("input.vw-name").value = "Overnight";
const from = form.querySelectorAll("select")[0];
from.value = ID(2);
[...form.querySelectorAll("button")].find((b) => b.textContent === "Make view").click();
ok("a new view is made as a copy", await until(() => server.sent.some((x) => x.path === "/api/view/new" && x.body.name === "Overnight" && x.body.from === ID(2) && x.body.read === "logbook")), JSON.stringify(server.sent.at(-1)));
await until(() => card(2)?.querySelector(".vw-first"));
ok("only the others can be made first", !card(1).querySelector(".vw-first") && !!card(2).querySelector(".vw-first") && !card(3).querySelector(".vw-first"));
w.state.view = `sv:${ID(1)}`;
card(2).querySelector(".vw-first").click();
ok("making one first asks SciLog", await until(() => server.sent.some((x) => x.path === `/api/view/${ID(2)}/first`)));
ok("the view chosen follows its panels to their new place", await until(() => w.state.view === `sv:${ID(2)}` && server.lastView.L1 === `sv:${ID(2)}`), `${w.state.view} ${server.lastView.L1}`);

process.exit(fails ? 1 : 0);
