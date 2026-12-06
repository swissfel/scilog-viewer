// The browser-only viewer (tools/build_web.py) against tools/fake_scilog.py, in Chromium:
// the token is entered and checked with "SciLog", the logbook is read and drawn with its
// images (through the service worker), a plot opens, and the writes go to "SciLog".
// Run by tests/test_web.py, which starts both servers: node test_web.mjs <site> <api log>.
import fs from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)("playwright");

const [site, log, casesPath, apiPid, sitePid] = process.argv.slice(2);
const token = fs.readFileSync(log, "utf8").match(/token: (\S+)/)[1];
const fail = (msg) => { console.error(msg); process.exit(1); };
const check = (ok, msg) => { if (!ok) fail(`FAILED: ${msg}`); console.log(`ok: ${msg}`); };

const browser = await chromium.launch();
try {
  const page = await (await browser.newContext({ viewport: { width: 1200, height: 900 } })).newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  page.on("dialog", (d) => d.accept());

  await page.goto(site);
  await page.waitForSelector("dialog[open] textarea");
  // the browser's cleaning of a post is the server's (content.py), the hostile parts gone in both
  const cases = JSON.parse(fs.readFileSync(casesPath, "utf8"));
  const compared = await page.evaluate((cases) => {
    const norm = (h) => { const d = document.implementation.createHTMLDocument(""); const x = d.createElement("div"); x.innerHTML = h; return x.innerHTML; };
    const named = (h) => h.replace(/&amp;name=[^"]*/g, "");  // the browser adds the file's name to a download link
    return cases.map((c) => {
      const js = ScilogBrowser.cleanPost(c.text, c.files);
      return { text: c.text, clean: named(norm(js)) === norm(c.clean), editor: norm(ScilogBrowser.editorHtml(c.text, c.files)) === norm(c.editor),
        unsafe: /\son\w+=|javascript:|<script|<iframe|<svg|<math|<style|<object|<embed|<form|<input|data:text/i.test(js), hostile: c.hostile, js };
    });
  }, cases);
  const differ = compared.filter((c) => !c.clean || !c.editor);
  check(differ.length === 0, `the page cleans ${cases.length} posts as the server does${differ.length ? `: ${JSON.stringify(differ.slice(0, 2))}` : ""}`);
  const leaks = compared.filter((c) => c.unsafe);
  check(leaks.length === 0, `nothing hostile survives the cleaning${leaks.length ? `: ${leaks.map((c) => c.js).join(" | ")}` : ""}`);

  await page.fill("dialog[open] textarea", "not.a-token");
  await page.click('dialog[open] button:has-text("Use this token")');
  await page.locator("dialog[open] .tk-note", { hasText: "Not accepted" }).waitFor();
  check(true, "a wrong token is refused");
  await page.fill("dialog[open] textarea", token);
  await page.click('dialog[open] button:has-text("Use this token")');
  await page.waitForEvent("load");
  await page.waitForSelector("#picker-list li");
  await page.click("#picker-list li");
  await page.waitForSelector("#flow .post");
  const posts = await page.locator("#flow .post").count();
  check(posts > 20, `the logbook is drawn (${posts} posts)`);

  await page.click('#composer button:has-text("Allow writing here")');
  const lb = await page.evaluate(() => state.logbook.id);
  const call = (path, method, body) => page.evaluate(async ([path, method, body]) => {
    const init = { method, headers: { "X-Eco-Scilog": "1" } };
    if (body && body.file) {  // a file upload: {file: [name, type, bytes]}
      const [name, type, bytes] = body.file;
      const form = new FormData();
      form.append("file", new File([new Uint8Array(bytes)], name, { type }));
      init.body = form;
    } else if (body) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
    const r = await fetch(path, init);
    return [r.status, await r.json()];
  }, [path, method, body]);
  const png = [...fs.readFileSync(new URL("../android/app/src/main/res/mipmap-hdpi/ic_launcher.png", import.meta.url))];
  const [st, up] = await call(`/api/upload?logbook=${lb}`, "POST", { file: ["icon.png", "image/png", png] });
  check(st === 200 && up.image && /^img\//.test(up.url), "an image is uploaded to SciLog");
  const tree = [...Buffer.from('<!doctype html><details open><summary>scan_4217</summary>x: 1</details>'
    + '<img id="pic" style="width:60px;height:40px" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==">')];
  const [, plotFile] = await call(`/api/upload?logbook=${lb}`, "POST", { file: ["scan_4217.html", "text/html", tree] });
  const [, dataFile] = await call(`/api/upload?logbook=${lb}`, "POST", { file: ["run 17.json", "application/json", [...Buffer.from('{"a": 1}')]] });
  const html = `<p>from the browser</p><figure class="image"><img src="${up.url}"></figure><p><a href="${plotFile.url}">scan_4217.html</a> <a href="${dataFile.url}">run 17.json</a></p>`;
  const [st2, post] = await call("/api/save", "POST", { logbook: lb, html, tags: ["web"] });
  check(st2 === 200 && post.html.includes(up.url) && post.html.includes('class="plot"') && post.tags[0] === "web", "a new post is saved with its files");

  await page.reload();
  await page.waitForSelector(`#p-${post.id}`);
  const mine = page.locator(`#p-${post.id}`);
  await mine.scrollIntoViewIfNeeded();
  const shown = await mine.evaluate(async (p) => {
    const img = p.querySelector("img");
    await new Promise((r) => (img.complete ? r() : img.addEventListener("load", r, { once: true })));
    return img.naturalWidth;
  });
  check(shown > 0, "its image comes through the service worker");
  await mine.locator(".plot .plot-toggle").click();
  const summary = await page.frameLocator(`#p-${post.id} .plot iframe`).locator("summary").textContent({ timeout: 10000 });
  check(summary === "scan_4217", "its interactive plot opens in a frame of its own");
  const plotFrame = page.frames().find((f) => /\/file\/[0-9a-f]{24}$/.test(f.url()));
  const inside = await plotFrame.evaluate(() => {
    let storage, parentPage;
    try { storage = localStorage.getItem("scilog-viewer-token"); } catch (e) { storage = "blocked"; }
    try { parentPage = parent.document.title; } catch (e) { parentPage = "blocked"; }
    return { origin: self.origin, storage, parentPage };
  });
  check(inside.origin === "null" && inside.storage === "blocked" && inside.parentPage === "blocked",
    "the plot runs in an origin of its own: neither the token nor the page can be reached from it");

  // a picture clicked in the plot is shown in the viewer's own lightbox
  await page.frameLocator(`#p-${post.id} .plot iframe`).locator("#pic").click();
  await page.waitForSelector("#lightbox img", { timeout: 5000 });
  check((await page.locator("#lightbox img").getAttribute("src")).startsWith("data:image/png"),
    "a picture in the plot opens in the viewer's lightbox");
  if (await page.locator("#lightbox").count()) await page.locator("#lightbox-close").click();
  // the bar under the plot sets its height; the toggle hides it and shows it again
  const plotIframe = mine.locator(".plot iframe");
  await mine.locator(".plot-grip").scrollIntoViewIfNeeded();
  const h0 = (await plotIframe.boundingBox()).height;
  const grip = await mine.locator(".plot-grip").boundingBox();
  await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2);
  await page.mouse.down();
  await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2 + 150, { steps: 5 });
  await page.mouse.up();
  const h1 = (await plotIframe.boundingBox()).height;
  check(Math.abs(h1 - h0 - 150) < 3, `dragging the bar under the plot makes it taller (${h0} -> ${h1})`);
  await mine.locator(".plot .plot-toggle").click();
  const hidden = await mine.locator(".plot-frame").isHidden();
  await mine.locator(".plot .plot-toggle").click();
  check(hidden && await mine.locator(".plot-frame").isVisible() && Math.abs((await plotIframe.boundingBox()).height - h1) < 3,
    "the plot folds in and out again, keeping its height");
  // in a tab of its own: its file, sandboxed there too, and a picture zooms inside it
  const [tab] = await Promise.all([page.context().waitForEvent("page"), mine.locator(".plot .plot-tab").click()]);
  await tab.waitForLoadState();
  check(await tab.locator("summary").textContent({ timeout: 10000 }) === "scan_4217", "the plot opens in a tab of its own");
  const tabInside = await tab.evaluate(() => self.origin);
  await tab.locator("#pic").click();
  check(tabInside === "null" && await tab.locator("#svz img").isVisible(), "in its tab it stays sandboxed and zooms its pictures itself");
  await tab.close();

  const download = await page.evaluate(async (href) => {
    const r = await fetch(href);
    return [r.status, r.headers.get("content-disposition"), r.headers.get("content-security-policy"), await r.text()];
  }, await mine.locator("a.attachment").getAttribute("href"));
  check(download[0] === 200 && /filename\*=UTF-8''run%2017\.json/.test(download[1]) && download[3] === '{"a": 1}',
    "an attachment is downloaded under its own name");
  const image = await page.evaluate(async (src) => (await fetch(src)).headers.get("content-security-policy"), up.url);
  check(image === "sandbox" && download[2] === "sandbox", "images and downloads opened by themselves are sandboxed");
  const policy = await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute("content");
  check(/script-src 'self' https:\/\/cdn\.jsdelivr\.net;/.test(policy) && /connect-src 'self' http:\/\/localhost:\d+ /.test(policy),
    "the page has its security policy (scripts from the site and the editor's CDN, connections to SciLog)");
  const blocked = await page.evaluate(async () => { try { await fetch("https://example.org/"); return "sent"; } catch (e) { return "blocked"; } });
  check(blocked === "blocked", "the page cannot send anything to another site");

  const [, ed] = await call(`/api/edit/${post.id}?logbook=${lb}`, "GET");
  const [st3, edited] = await call(`/api/save/${post.id}`, "PATCH", { logbook: lb, html: ed.html.replace("from the browser", "edited in the browser"), tags: [], updated: ed.updated });
  check(st3 === 200 && edited.text.startsWith("edited in the browser") && edited.html.includes(up.url), "the post is edited, its files kept");
  const [st4] = await call(`/api/save/${post.id}`, "PATCH", { logbook: lb, html: "<p>x</p>", tags: [], updated: "2000-01-01T00:00:00.000Z" });
  check(st4 === 409, "an edit over someone else's is refused");
  const [st5, commented] = await call("/api/save", "POST", { logbook: lb, html: "<p>a comment</p>", tags: [], comment_on: post.id });
  check(st5 === 200 && commented.comments.length === 1, "a comment is saved under the post");
  const [st6, tasks] = await call("/api/task", "POST", { logbook: lb, text: "a task from the browser" });
  check(st6 === 200 && tasks.tasks.some((t) => t.text === "a task from the browser"), "a task is added");
  const [st7, gone] = await call(`/api/delete/${post.id}`, "POST", { logbook: lb });
  check(st7 === 200 && gone.removed === post.id, "the post is deleted");
  const cspErrors = problems.filter((p) => /Content Security Policy/.test(p) && !/example\.org/.test(p));
  check(cspErrors.length === 0, `nothing of the viewer's own is refused by the policy${cspErrors.length ? `: ${cspErrors.join(" | ")}` : ""}`);
  problems.splice(0, problems.length, ...problems.filter((p) => !/example\.org|Failed to fetch/.test(p)));

  // -- offline copies: made through the panel, read without the token, then without any network
  const [, img2] = await call(`/api/upload?logbook=${lb}`, "POST", { file: ["offline.png", "image/png", png] });
  const [, plot2] = await call(`/api/upload?logbook=${lb}`, "POST", { file: ["tree.html", "text/html", tree] });
  const [, keptPost] = await call("/api/save", "POST", { logbook: lb, tags: [],
    html: `<p>kept offline</p><figure class="image"><img src="${img2.url}"></figure><p><a href="${plot2.url}">tree.html</a></p>` });
  const lbName = await page.evaluate(() => state.logbook.name);
  const keptText = () => page.locator("#offline-dialog li", { hasText: lbName }).locator(".of-kept").textContent();
  await page.click("#offline-button");
  await page.waitForSelector("#offline-dialog li input[type=checkbox]");
  await page.evaluate(() => { ScilogBrowser.offline.large = 1; });  // so that this small copy counts as a large one
  await page.locator("#offline-dialog li", { hasText: lbName }).locator("input").check();
  await page.click("#offline-dialog .of-foot button.primary");
  await page.waitForSelector("#offline-dialog .of-ask", { timeout: 60000 });
  const question = await page.locator("#offline-dialog .of-ask").textContent();
  check(/large/.test(question) && /really intended/.test(question), "a large copy is asked about before it is made");
  await page.click('#offline-dialog .of-ask button:has-text("Only the text")');
  // locators, not waitForFunction with an argument: older Playwrights evaluate that as a string, which the page's policy refuses
  const keptCell = (text) => page.locator("#offline-dialog li", { hasText: lbName }).locator(".of-kept", { hasText: text });
  await keptCell("text only").waitFor({ timeout: 60000 });
  let kept = await page.evaluate(() => ScilogBrowser.offline.summary());
  check(kept.length === 1 && !kept[0].withFiles && kept[0].posts > 20, `a logbook is kept as text only (${await keptText()})`);
  await page.evaluate(() => { ScilogBrowser.offline.large = 500 * 2 ** 20; });
  await page.click("#offline-dialog .of-foot button.primary");  // the checked one again, now with its files
  await keptCell(/ files /).waitFor({ timeout: 120000 });
  kept = await page.evaluate(() => ScilogBrowser.offline.summary());
  check(kept[0].withFiles && kept[0].files >= 2 && kept[0].bytes > 0, `and with its images and attachments (${await keptText()})`);
  await page.click('#offline-dialog .of-foot button:has-text("Close")');

  const [st8, after] = await call("/api/token/forget", "POST", {});
  const left = await page.evaluate(() => Object.keys(localStorage).filter((k) => /token/.test(k)));
  check(st8 === 200 && left.length === 0 && after.offline, "the token can be forgotten in this browser");

  const readKept = async (what) => {
    await page.reload();
    await page.waitForSelector(`#p-${keptPost.id}`, { timeout: 20000 });
    const post = page.locator(`#p-${keptPost.id}`);
    await post.scrollIntoViewIfNeeded();
    const width = await post.evaluate(async (p) => {
      const img = p.querySelector("img");
      await new Promise((r) => (img.complete ? r() : (img.addEventListener("load", r, { once: true }), img.addEventListener("error", r, { once: true }))));
      return img.naturalWidth;
    });
    await post.locator(".plot .plot-toggle").click();
    const summary = await page.frameLocator(`#p-${keptPost.id} .plot iframe`).locator("summary").textContent({ timeout: 10000 });
    const badgeText = await page.locator("#token-badge").textContent();
    const composer = await page.locator("#composer").textContent();
    check(width > 0 && summary === "scan_4217" && /Offline/.test(badgeText) && /offline copy/.test(composer),
      `the kept logbook is read ${what}, with its images and plots, and not written to`);
  };
  await readKept("without a token");
  process.kill(Number(apiPid));
  process.kill(Number(sitePid));
  await new Promise((r) => setTimeout(r, 800));
  await readKept("with neither SciLog nor the web site reachable");
  problems.splice(0, problems.length, ...problems.filter((p) => !/Failed to load resource|ERR_CONNECTION_REFUSED/.test(p)));
  check(problems.length === 0, `no errors in the page${problems.length ? `: ${problems.join(" | ")}` : ""}`);
} finally {
  await browser.close();
}
