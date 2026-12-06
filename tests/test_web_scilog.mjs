// When SciLog does not let the viewer's site call it (no CORS, as at PSI): the web site says so precisely,
// offers the bookmark, and the viewer started from it inside SciLog's own page reads and writes SciLog
// there, with SciLog's login. Run by tests/test_web_scilog.py: node test_web_scilog.mjs <site> <scilog> <log> <post id> <api pid>
import fs from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)("playwright");
const [site, scilog, log, postId, apiPid, sitePid] = process.argv.slice(2);
const token = fs.readFileSync(log, "utf8").match(/token: (\S+)/)[1];
const fail = (msg) => { console.error(msg); process.exit(1); };
const check = (ok, msg) => { if (!ok) fail(`FAILED: ${msg}`); console.log(`ok: ${msg}`); };

const browser = await chromium.launch();
try {
  const context = await browser.newContext({ viewport: { width: 1200, height: 900 } });
  const page = await context.newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("dialog", (d) => d.accept());

  // the web site: refused, and told so
  await page.goto(site);
  await page.waitForSelector("dialog[open] textarea");
  await page.fill("dialog[open] textarea", token);
  await page.click('dialog[open] button:has-text("Use this token")');
  const note = await page.locator("dialog[open] .tk-note", { hasText: "Not accepted" }).textContent({ timeout: 20000 });
  check(/does not let this web site/.test(note) && /CORS/.test(note), "a SciLog that refuses the site is told apart from no network");
  const card = page.locator("dialog[open] details", { hasText: "inside SciLog's own page" });
  check(await card.count() === 1, "the token window offers the viewer inside SciLog's own page");
  const bookmark = await card.locator("a.tk-bookmarklet").getAttribute("href");
  check(bookmark.startsWith("javascript:") && bookmark.includes(`b='${site}'`) && bookmark.includes("inject.js") && bookmark.includes("onerror"),
    "with a bookmark that loads it from this site (and opens this site when it cannot)");

  // SciLog's own page, logged in; the bookmark clicked there
  const sl = await context.newPage();
  sl.on("pageerror", (e) => problems.push(e.message));
  sl.on("dialog", (d) => d.accept());
  await sl.goto(scilog);
  await sl.evaluate((code) => { (0, eval)(decodeURIComponent(code.slice("javascript:".length))); }, bookmark);
  await sl.waitForSelector("#picker-list li", { timeout: 20000 });
  await sl.click("#picker-list li");
  await sl.waitForSelector(`#p-${postId}`, { timeout: 20000 });
  const status = await sl.evaluate(() => fetch("/api/token").then((r) => r.json()));
  check(status.ok && /SciLog's own login/.test(status.identity), "inside SciLog's page the viewer reads with SciLog's own login, no token entered");
  const post = sl.locator(`#p-${postId}`);
  await post.scrollIntoViewIfNeeded();
  const img = await post.evaluate(async (p) => {
    const i = p.querySelector("img");
    await new Promise((r) => (i.complete ? r() : (i.addEventListener("load", r, { once: true }), i.addEventListener("error", r, { once: true }))));
    return [i.getAttribute("src"), i.naturalWidth];
  });
  check(img[1] > 0 && img[0].startsWith(`${new URL(scilog).origin}/api/v1/images/`), "its images come straight from SciLog, with SciLog's login cookie");
  const attachment = post.locator("a.attachment");
  check((await attachment.getAttribute("download")) !== null && /\/filesnippet\/[0-9a-f]{24}\/files$/.test(await attachment.getAttribute("href")),
    "attachments are saved from SciLog, never opened in SciLog's origin");
  await post.locator(".plot .plot-toggle").click();
  const summary = await sl.frameLocator(`#p-${postId} .plot iframe`).locator("summary").textContent({ timeout: 10000 });
  const frame = sl.frames().find((f) => f !== sl.mainFrame());
  const inside = await frame.evaluate(() => {
    let storage, parentPage;
    try { storage = localStorage.getItem("id_token"); } catch (e) { storage = "blocked"; }
    try { parentPage = parent.document.title; } catch (e) { parentPage = "blocked"; }
    return { origin: self.origin, storage, parentPage };
  });
  check(summary === "scan_4217" && inside.origin === "null" && inside.storage === "blocked" && inside.parentPage === "blocked",
    "its plot opens sandboxed: SciLog's login cannot be reached from it");
  await sl.frameLocator(`#p-${postId} .plot iframe`).locator("#pic").click();
  await sl.waitForSelector("#lightbox img", { timeout: 5000 });
  check((await sl.locator("#lightbox img").getAttribute("src")).startsWith("data:image/png"),
    "a picture in its plot opens in the viewer's lightbox inside SciLog's page");
  await sl.locator("#lightbox-close").click();
  const [tab] = await Promise.all([sl.context().waitForEvent("page"), post.locator(".plot .plot-tab").click()]);
  const tabFrame = tab.frameLocator("iframe");
  check(await tabFrame.locator("summary").textContent({ timeout: 10000 }) === "scan_4217", "its plot opens in a tab of its own");
  await tabFrame.locator("#pic").click();
  const tabOrigin = await tab.frames().find((f) => f !== tab.mainFrame()).evaluate(() => self.origin);
  check(tabOrigin === "null" && await tabFrame.locator("#svz img").isVisible(), "sandboxed there too, zooming its pictures itself");
  check(await tab.evaluate(() => window.opener === null), "and once the plot is written the tab no longer holds SciLog's page");
  await tab.close();

  await sl.click('#composer button:has-text("Allow writing here")');
  const lb = await sl.evaluate(() => state.logbook.id);
  const saved = await sl.evaluate(async ([lb]) => {
    const png = await (await fetch(document.querySelector("#flow img").src)).blob();
    const form = new FormData();
    form.append("file", new File([png], "again.png", { type: "image/png" }));
    const up = await (await fetch(`/api/upload?logbook=${lb}`, { method: "POST", body: form })).json();
    const r = await fetch("/api/save", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ logbook: lb, tags: [], html: `<p>written inside SciLog's page</p><figure class="image"><img src="${up.url}"></figure>` }) });
    return [r.status, await r.json()];
  }, [lb]);
  check(saved[0] === 200 && saved[1].html.includes("/api/v1/images/") && saved[1].text.startsWith("written inside"),
    "and writes there: a post with an uploaded image is saved");
  const raw = await sl.evaluate(async (id) => (await fetch(`/api/v1/basesnippets/${id}`)).json(), saved[1].id);
  check(/<img[^>]+src=""[^>]+title="/.test(raw.textcontent) || /<img[^>]+title="[^"]+"[^>]+src=""/.test(raw.textcontent),
    "stored as SciLog stores an image (named by its hash, not by an address)");
  check(problems.length === 0, `no errors in the pages${problems.length ? `: ${problems.join(" | ")}` : ""}`);

  // offline copies made inside SciLog's page: handed over to the site's window, which keeps them
  await sl.click("#offline-button");
  const lbName = await sl.evaluate(() => state.logbook.name);
  await sl.locator("#offline-dialog li", { hasText: lbName }).locator("input").check();
  const [receiver] = await Promise.all([context.waitForEvent("page"), sl.click("#offline-dialog .of-foot button.primary")]);
  await receiver.locator("#receive-box", { hasText: "kept offline here" }).waitFor({ timeout: 60000 });
  check(new URL(receiver.url()).origin === new URL(site).origin, "keeping a logbook inside SciLog's page hands it to the site's own window");
  await sl.locator("#offline-dialog li", { hasText: lbName }).locator(".of-kept", { hasText: / files / }).waitFor({ timeout: 30000 });
  check(true, "and the panel there shows it kept, with its files");
  // another origin (127.0.0.1 is not localhost) opening the site's window cannot hand it anything
  const forged = await context.newPage();
  await forged.goto(scilog.replace("localhost", "127.0.0.1"));
  await forged.evaluate(async (siteUrl) => {
    const w = window.open(`${siteUrl}#receive`, "forged");
    const book = { id: "f".repeat(24), logbook: { id: "f".repeat(24), name: "forged" }, raw: [], fileIds: [] };
    for (let i = 0; i < 12; i++) {
      await new Promise((r) => setTimeout(r, 400));
      try { w.postMessage({ t: "book", seq: i, book }, "*"); w.postMessage({ t: "done", seq: 100 + i }, "*"); } catch (e) { /* loading */ }
    }
  }, site);

  // no SciLog at all: said as such
  process.kill(Number(apiPid));
  await new Promise((r) => setTimeout(r, 500));
  const fresh = await (await browser.newContext()).newPage();
  await fresh.goto(site);
  await fresh.waitForSelector("dialog[open] textarea");
  await fresh.fill("dialog[open] textarea", token);
  await fresh.click('dialog[open] button:has-text("Use this token")');
  const gone = await fresh.locator("dialog[open] .tk-note", { hasText: "Not accepted" }).textContent({ timeout: 20000 });
  check(/cannot be reached/.test(gone) && !/CORS/.test(gone), "a SciLog that is not there at all is said to be unreachable");

  // the kept logbook on the site: without a login, then without any network, opened by the same bookmark
  const readKept = async (pg, what) => {
    await pg.waitForSelector(`#p-${postId}`, { timeout: 20000 });
    const post = pg.locator(`#p-${postId}`);
    await post.scrollIntoViewIfNeeded();
    const width = await post.evaluate(async (p) => {
      const i = p.querySelector("img");
      await new Promise((r) => (i.complete ? r() : (i.addEventListener("load", r, { once: true }), i.addEventListener("error", r, { once: true }))));
      return i.naturalWidth;
    });
    const badge = await pg.locator("#token-badge").textContent();
    check(width > 0 && /Offline/.test(badge), `the site shows the kept logbook ${what}, with its images`);
  };
  const off = await context.newPage();
  await off.goto(`${site}#lb=${lb}`);
  await readKept(off, "without a SciLog login");
  const names = await off.evaluate(async () => (await ScilogBrowser.offline.summary()).map((k) => k.name));
  check(names.length === 1 && names[0] === lbName, "and nothing another origin tried to hand it");
  process.kill(Number(sitePid));
  await new Promise((r) => setTimeout(r, 500));
  const blank = await context.newPage();
  await blank.goto("about:blank");
  await Promise.all([blank.waitForURL((u) => u.href.startsWith(site), { timeout: 20000 }),
    blank.evaluate((code) => { (0, eval)(decodeURIComponent(code.slice("javascript:".length))); }, bookmark)]);
  await readKept(blank, "from the bookmark with neither SciLog nor the site reachable");
} finally {
  await browser.close();
}
