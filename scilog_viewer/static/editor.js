// SciLog viewer: writing. CKEditor 5 (the editor SciLog itself uses, same
// version, so posts look the same in both), in a dialog that does not take
// reading space. Images and files are uploaded to SciLog as soon as they are
// inserted; every change is kept as a draft in this browser until it is saved.
"use strict";

const CKE_VERSION = "48.5.2";
const CKE_BASE = `https://cdn.jsdelivr.net/npm/ckeditor5@${CKE_VERSION}/dist/browser`;
let ckeLoading = null;

// where this logbook may be written to, the editor's code is fetched while nothing else happens,
// so that "New post" opens without waiting for the download
function preloadEditor() {
  if (window.CKEDITOR || ckeLoading || !canWrite()) return;
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1500));
  setTimeout(() => idle(() => { if (canWrite()) loadEditorCode().catch(() => {}); }), 3000);
}

function loadEditorCode() {
  if (window.CKEDITOR) return Promise.resolve(window.CKEDITOR);
  if (ckeLoading) return ckeLoading;
  ckeLoading = new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = `${CKE_BASE}/ckeditor5.css`;
    document.head.append(css);
    const script = document.createElement("script");
    script.src = `${CKE_BASE}/ckeditor5.umd.js`;
    script.onload = () => resolve(window.CKEDITOR);
    script.onerror = () => { ckeLoading = null; reject(new Error("the editor could not be loaded (no internet access from this browser?)")); };
    document.head.append(script);
  });
  return ckeLoading;
}

async function writeApi(path, method, body, isForm = false) {
  let r;
  try {
    r = await fetch(path, {
      method, credentials: "same-origin",
      headers: Object.assign({ "X-Eco-Scilog": "1" }, isForm ? {} : { "Content-Type": "application/json" }),
      body: isForm ? body : JSON.stringify(body),
    });
  } catch (e) {            // the viewer's own program is away: the bar says so and waits for it
    if (typeof serverGone === "function") serverGone();
    throw new Error("the viewer's program is not running: what you wrote is kept here");
  }
  if (typeof serverBack === "function") serverBack();
  let data = {};
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error(data.error || `${r.status} ${r.statusText}`);
  return data;
}

// -- uploads at insertion ----------------------------------------------------------------

class EcoUploadAdapter {
  constructor(loader, ctx) { this.loader = loader; this.ctx = ctx; }
  async upload() {
    const file = await this.loader.file;
    const form = new FormData();
    form.append("file", file, file.name || "pasted.png");
    this.ctx.pending++;
    this.ctx.status(`uploading ${file.name || "image"} ...`);
    try {
      const r = await writeApi(`/api/upload?logbook=${this.ctx.logbook}${this.ctx.postId ? `&post=${this.ctx.postId}` : ""}`, "POST", form, true);
      this.ctx.status(`${file.name || "image"} uploaded`);
      return { default: r.url };
    } catch (e) {
      this.ctx.status(`upload failed: ${e.message}`, true);
      throw e.message;
    } finally {
      this.ctx.pending--;
    }
  }
  abort() {}
}

// -- the dialog ----------------------------------------------------------------------------------

const draftKey = (logbook, postId) => `eco-scilog-draft:${logbook}:${postId || "new"}`;

function readDraft(key) { try { return JSON.parse(localStorage.getItem(key) || "null"); } catch (e) { return null; } }
function writeDraft(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* full or private */ } }
function dropDraft(key) { try { localStorage.removeItem(key); } catch (e) { /* private */ } }

// how long a new post stays editable; SciLog's own default is 3 days
const EDIT_DAYS_DEFAULT = 30;

// where the editor sits: in the middle (modal), docked at the bottom or the side
// (the logbook stays readable and scrollable beside it), or full screen; it can be folded
const DOCKS = { center: "In the middle", bottom: "Docked at the bottom: read the logbook while writing",
                side: "Docked at the side: read the logbook while writing", full: "Full screen" };
function editorDock() {
  const d = storageGet("eco-scilog-editor-dock");
  if (window.matchMedia("(max-width: 760px)").matches) return d === "center" ? "center" : "full";
  return d in DOCKS ? d : "center";
}

function placeEditor(dialog, dock, folded = dialog.classList.contains("folded")) {
  if (dialog.open) dialog.close();
  for (const d of Object.keys(DOCKS)) dialog.classList.toggle(`dock-${d}`, d === dock);
  dialog.classList.toggle("folded", folded);
  dialog.dataset.dock = dock;
  const docked = dock === "bottom" || dock === "side";
  document.body.classList.toggle("ed-dock-bottom", dock === "bottom");
  document.body.classList.toggle("ed-dock-side", dock === "side");
  document.body.classList.toggle("ed-folded", docked && folded);
  // never a modal dialog: CKEditor draws its toolbars for images, links and tables
  // outside the editor, and a modal dialog's top layer would cover them; the middle
  // and full screen get a shade of their own instead
  document.body.classList.toggle("ed-modal", !docked);
  if (!docked && !document.getElementById("editor-shade")) {
    document.body.append(el("div", { id: "editor-shade" }));
  }
  if (docked) document.getElementById("editor-shade")?.remove();
  dialog.show();
  dialog.querySelectorAll(".ed-dock button").forEach((b) => b.classList.toggle("active", b.dataset.dock === dock));
  const fold = dialog.querySelector(".ed-fold");
  if (fold) { fold.textContent = folded ? "▴" : "▾"; fold.title = folded ? "Unfold the editor" : "Fold the editor away (the draft stays)"; fold.hidden = !docked; }
}

// drag the editor's inner edge to resize it while docked
function editorGrip(dialog) {
  const grip = el("div", { class: "ed-grip", title: "Drag to resize" });
  grip.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    const side = dialog.dataset.dock === "side";
    const move = (ev) => {
      if (side) document.documentElement.style.setProperty("--ed-w", `${Math.max(320, Math.min(window.innerWidth - ev.clientX, window.innerWidth * 0.75))}px`);
      else document.documentElement.style.setProperty("--ed-h", `${Math.max(180, Math.min(window.innerHeight - ev.clientY, window.innerHeight * 0.8))}px`);
    };
    const up = () => {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      document.body.classList.remove("resizing");
      storageSet(side ? "eco-scilog-editor-w" : "eco-scilog-editor-h", getComputedStyle(document.documentElement).getPropertyValue(side ? "--ed-w" : "--ed-h").trim());
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
  });
  return grip;
}
for (const [key, prop] of [["eco-scilog-editor-w", "--ed-w"], ["eco-scilog-editor-h", "--ed-h"]]) {
  const v = storageGet(key);
  if (v) document.documentElement.style.setProperty(prop, v);
}

async function openEditor({ logbook, logbookName, postId = null, onSaved, near = null, comment = null, reply = null, isComment = false }) {
  const open = document.getElementById("editor-dialog");
  if (open) {  // one editor at a time: bring it back
    placeEditor(open, open.dataset.dock || editorDock(), false);
    toast("Finish or close the open editor first");
    return;
  }
  let start = { html: "", tags: (comment || reply)?.tags || [], updated: null };
  const key = draftKey(logbook, postId) + (near ? `:${near.where}:${near.id}` : "") + (comment ? `:comment:${comment.id}` : "") + (reply ? `:reply:${reply.id}` : "");
  const dialog = el("dialog", { id: "editor-dialog" });
  const statusLine = el("span", { class: "ed-status" });
  const title = el("strong", { text: postId ? (isComment ? "Edit comment" : "Edit post")
    : comment ? `Comment on ${comment.label}` : reply ? `Reply to ${reply.label}`
    : near ? `New post, inserted ${near.where === "before" ? "before" : "after"} ${near.label}` : `New post in ${logbookName}` });
  const days = el("input", { type: "number", min: "1", max: "3650", step: "1", class: "ed-days",
    value: storageGet("eco-scilog-edit-days") || String(EDIT_DAYS_DEFAULT) });
  const period = postId ? null : el("label", { class: "ed-period", title: "How long this post stays editable in SciLog (SciLog's own default is 3 days). Set once, when posting." },
    "Edit period ", days, " days");
  const tagsInput = el("input", { class: "ed-tags", placeholder: "Tags, comma separated", autocomplete: "off" });
  const area = el("div", { class: "ed-area" }, el("p", { class: "hint" }, el("span", { class: "spinner", "aria-hidden": "true" }), " Loading the editor …"));
  const saveButton = el("button", { class: "primary", title: "Save to SciLog (Ctrl+Enter)" }, postId ? "Save changes" : comment ? "Comment" : reply ? "Reply" : "Post");
  const attach = el("input", { type: "file", multiple: "", hidden: "" });
  // "Post to …": a new post (not a comment, reply or insertion) sent to another logbook,
  // with a copy here if wanted, and shared with everyone logged in if wanted
  const dest = { open: false, target: logbook, copy: true, share: false };
  const canPostTo = !postId && !comment && !reply && !near && !isComment;
  const toPanel = el("div", { class: "ed-to", hidden: "" });
  const toButton = canPostTo ? el("button", { class: "ed-to-btn", title: "Post to another logbook, keep a copy here, share it with everyone",
    onclick: () => { dest.open = !dest.open; drawPostTo(); } }, "Post to … ▾") : null;
  const lbName = (id) => (state.logbooks.find((l) => l.id === id) || {}).name || (id === logbook ? logbookName : id);
  function drawPostTo() {
    toPanel.hidden = !dest.open;
    toButton?.classList.toggle("open", dest.open);
    const elsewhere = dest.open && dest.target !== logbook;
    saveButton.textContent = elsewhere ? `Post to ${lbName(dest.target)}` : "Post";
    if (!dest.open) return;
    const pick = el("button", { class: "ed-to-pick", title: "Choose the logbook", onclick: (ev) => choose(ev.currentTarget, {
      placeholder: "Logbook name, pgroup or location",
      items: () => state.logbooks.map((l) => ({ value: l.id, label: (l.name || l.id) + (l.id === logbook ? " (this one)" : ""),
        meta: [l.pgroup, l.location, mayWriteTo(l.id) ? "" : "writing not on yet: asked when posting"].filter(Boolean).join(" · ") })),
      pick: (id) => { dest.target = id; drawPostTo(); },
    }) }, `${lbName(dest.target)} ▾`);
    const copy = el("input", { type: "checkbox", ...(dest.copy ? { checked: "" } : {}), ...(elsewhere ? {} : { disabled: "" }) });
    copy.onchange = () => { dest.copy = copy.checked; };
    const share = el("input", { type: "checkbox", ...(dest.share ? { checked: "" } : {}) });
    share.onchange = () => { dest.share = share.checked; };
    toPanel.replaceChildren(
      el("div", { class: "ed-to-row" }, el("span", { class: "ed-to-label", text: "Post to:" }), pick),
      el("label", { class: "ed-to-row", title: elsewhere ? "The same post (text, tags, files, edit period) also in this logbook" : "Choose another logbook first" },
        copy, ` Also keep a copy in ${logbookName}`),
      el("label", { class: "ed-to-row", title: "Readable by everyone logged in to SciLog (any PSI account), with its attachments; undo from the post's ⋯ menu" },
        share, " 🌐 Share with everyone with a PSI account (the link is shown after posting)"));
  }
  const ctx = {
    logbook, postId, pending: 0,
    status(text, bad = false) { statusLine.textContent = text; statusLine.classList.toggle("bad", bad); },
  };
  dialog.append(
    editorGrip(dialog),
    el("div", { class: "ed-head" }, title, el("span", { class: "spacer" }),
      el("span", { class: "ed-dock" }, ...[["center", "▭"], ["bottom", "⬓"], ["side", "◨"], ["full", "⤢"]].map(([d, icon]) =>
        el("button", { "data-dock": d, title: DOCKS[d], onclick: () => { storageSet("eco-scilog-editor-dock", d); placeEditor(dialog, d, false); } }, icon))),
      el("button", { class: "ed-fold", onclick: () => placeEditor(dialog, dialog.dataset.dock, !dialog.classList.contains("folded")) }, "▾"),
      el("button", { title: "Close (the draft is kept)", onclick: () => close() }, "✕")),
    area,
    toPanel,
    el("div", { class: "ed-foot" },
      tagsInput, period,
      state.me?.as_beamline ? el("span", { class: "ed-as", title: "Whose access the viewer uses: the badge in the bar changes it",
        text: "👥 saved as the beamline account" }) : null,
      el("button", { title: "Attach files: HTML files become interactive plots", onclick: () => attach.click() }, "📎 Attach"),
      attach, statusLine, el("span", { class: "spacer" }),
      el("button", { onclick: () => close() }, "Cancel"), toButton, saveButton));
  document.body.append(dialog);
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  // Escape closes (a non-modal dialog does not on its own), unless CKEditor uses it for one of its balloons
  dialog.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !document.querySelector(".ck-balloon-panel_visible")) { e.preventDefault(); close(); }
  });
  placeEditor(dialog, editorDock(), false);
  // the folded title bar unfolds on a click
  title.addEventListener("click", () => { if (dialog.classList.contains("folded")) placeEditor(dialog, dialog.dataset.dock, false); });

  let editor = null;
  let outlineCard = null;   // headctx.js: where a heading lands
  let dirty = false;

  function close(force = false) {
    if (!force && dirty && !confirm("Close the editor? Your changes stay as a draft in this browser and come back the next time you open it.")) return;
    outlineCard?.destroy();
    editor?.destroy();
    dialog.close();
    dialog.remove();
    document.body.classList.remove("ed-dock-bottom", "ed-dock-side", "ed-folded", "ed-modal");
    document.getElementById("editor-shade")?.remove();
  }

  try {
    if (postId) {
      start = await api(`/api/edit/${postId}?logbook=${logbook}`);
    }
    const CK = await loadEditorCode();
    const draft = readDraft(key);
    let initial = start.html, tags = start.tags;
    if (draft && draft.html !== start.html && confirm(`Restore the unsaved draft from ${new Date(draft.t).toLocaleString()}?`)) {
      initial = draft.html;
      tags = draft.tags;
    }
    tagsInput.value = (tags || []).join(", ");
    area.replaceChildren();
    const holder = el("div");
    area.append(holder);
    editor = await CK.ClassicEditor.create(holder, editorConfig(CK, ctx, initial));
    editor.plugins.get("FileRepository").createUploadAdapter = (loader) => new EcoUploadAdapter(loader, ctx);
    window.ecoEditor = editor;  // the open editor, for the browser console (and tests)
    // comments are not in the outline: no card for them
    if (typeof attachHeadingContext === "function" && !comment && !isComment) {
      try { outlineCard = attachHeadingContext(editor, dialog, { postId, near }); } catch (e) { console.warn("outline card:", e); }
    }
    const keep = () => { dirty = true; writeDraft(key, { html: editor.getData(), tags: tagList(), t: Date.now() }); ctx.status("draft kept in this browser"); };
    editor.model.document.on("change:data", keep);
    tagsInput.addEventListener("input", keep);
    editor.editing.view.focus();
  } catch (e) {
    area.replaceChildren(el("p", { class: "hint bad", text: `The editor could not open: ${e.message}` }));
    return;
  }

  function tagList() { return tagsInput.value.split(",").map((t) => t.trim()).filter(Boolean); }

  attach.onchange = async () => {
    for (const file of attach.files) {
      const form = new FormData();
      form.append("file", file, file.name);
      ctx.pending++;
      ctx.status(`uploading ${file.name} ...`);
      try {
        const r = await writeApi(`/api/upload?logbook=${logbook}${postId ? `&post=${postId}` : ""}`, "POST", form, true);
        if (r.image) editor.execute("insertImage", { source: r.url });
        else editor.model.change((writer) => {
          const link = writer.createText(r.name, { linkHref: r.url });
          editor.model.insertContent(link, editor.model.document.selection);
        });
        ctx.status(`${file.name} attached${/\.html?$/i.test(file.name) ? " (shown as an interactive plot)" : ""}`);
      } catch (e) {
        ctx.status(`${file.name}: ${e.message}`, true);
      } finally {
        ctx.pending--;
      }
    }
    attach.value = "";
  };

  async function save() {
    if (ctx.pending) { ctx.status("wait until the uploads have finished", true); return; }
    const html = editor.getData();
    if (/<img[^>]+src="(data|blob):/.test(html)) { ctx.status("an image has not been uploaded yet", true); return; }
    if (!html.trim()) { ctx.status("the post is empty", true); return; }
    saveButton.disabled = true;
    const label = saveButton.textContent;
    saveButton.replaceChildren(el("span", { class: "spinner", "aria-hidden": "true" }), " Saving …");
    const unbusy = () => { saveButton.textContent = label; saveButton.disabled = false; };
    ctx.status("saving to SciLog ...");
    try {
      const body = { logbook, html, tags: tagList(), updated: start.updated };
      if (!postId) {
        const d = Number(days.value);
        if (!(d >= 1 && d <= 3650)) { ctx.status("the edit period must be 1 to 3650 days", true); unbusy(); return; }
        body.edit_days = d;
        storageSet("eco-scilog-edit-days", String(d));
        if (near) body[near.where === "before" ? "before" : "after"] = near.id;
        if (comment) body.comment_on = comment.id;
        if (reply) body.reply_to = reply.id;
      }
      if (canPostTo && dest.open && (dest.target !== logbook || dest.share)) {
        const alsoIn = dest.target !== logbook && dest.copy ? logbook : null;
        for (const lb of [dest.target, alsoIn]) {
          if (lb && !(await allowWritingTo(lb, lbName(lb)))) { ctx.status("not posted: writing is not switched on there", true); unbusy(); return; }
        }
        const res = await writeApi("/api/save-to", "POST", { target: dest.target, html, tags: body.tags, edit_days: body.edit_days, also_in: alsoIn, share: dest.share });
        dropDraft(key);
        dirty = false;
        close(true);
        const here = dest.target === logbook ? res.post : res.copy;
        if (here && onSaved) onSaved(here);
        showPosted(res, dest.target, lbName(dest.target), alsoIn, dest.share);
        return;
      }
      const post = postId ? await writeApi(`/api/save/${postId}`, "PATCH", body) : await writeApi("/api/save", "POST", body);
      dropDraft(key);
      dirty = false;
      close(true);
      onSaved && onSaved(post);
    } catch (e) {
      ctx.status(`not saved: ${e.message}`, true);  // the draft stays
      unbusy();
    }
  }
  saveButton.onclick = save;
  dialog.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } });
}

function mayWriteTo(id) {
  const w = state.me?.write_logbooks;
  return !!state.me?.writes && (w === "all" || (w || []).includes(id));
}

// writing to a logbook other than the open one: switched on there first, if the user agrees
async function allowWritingTo(id, name) {
  if (mayWriteTo(id)) return true;
  if (!state.me?.writes) return false;
  if (!confirm(`Allow writing to "${name}"?\n\nThe post goes there, and you can then post to it from here. ` +
               (window.ScilogBrowser ? "This is remembered in this browser." : "This is remembered for you (in ~/.config/scilog-viewer/config.json)."))) return false;
  try { state.me = await writeApi("/api/write-logbook", "POST", { logbook: id, on: true }); }
  catch (e) { toast(`Not switched on: ${e.message}`); return false; }
  return mayWriteTo(id);
}

// after "Post to …": where it went and, shared, the links to give to others
function showPosted(res, target, targetName, alsoIn, shared) {
  const elsewhere = target !== state.logbook?.id;
  if (!shared) {
    toast(elsewhere ? `Posted to ${targetName}${alsoIn ? ", with a copy here" : ""}` : "Saved to SciLog");
    return;
  }
  document.getElementById("posted-dialog")?.remove();
  const viewerLink = (lb, id) => `${location.origin}/#lb=${lb}&post=${id}`;
  const lbOf = (id) => state.logbooks.find((l) => l.id === id) || { id, name: id };
  const row = (label, text, hint) => el("div", { class: "pd-row" },
    el("div", { class: "pd-label", text: label }),
    el("div", { class: "pd-line" }, el("input", { class: "pd-link", value: text, readonly: "", onfocus: (e) => e.target.select() }),
      el("button", { onclick: () => copyText(text, label) }, "Copy")),
    hint ? el("div", { class: "pd-hint", text: hint }) : null);
  const dialog = el("dialog", { id: "posted-dialog" });
  dialog.append(
    el("div", { class: "ed-head" }, el("strong", { text: `Posted to ${targetName}${alsoIn ? ", with a copy here" : ""}` }), el("span", { class: "spacer" }),
      el("button", { title: "Close", onclick: () => dialog.close() }, "✕")),
    el("div", { class: "pd-body" },
      el("p", { text: "🌐 Readable by everyone logged in to SciLog (any PSI account), with its attachments." }),
      row("SciLog link and time", scilogLogbookLink(res.post, lbOf(target)),
        "SciLog has no link to a single post yet: the logbook's address, with the post's time and title to find it by."),
      row("Link for the SciLog viewer", viewerLink(target, res.post.id), "Opens the post itself, for people who use this viewer."),
      res.copy && elsewhere ? row("The copy here, in the viewer", viewerLink(state.logbook.id, res.copy.id)) : null));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

function editorConfig(CK, ctx, initial) {
  const want = [
    "Essentials", "Autoformat", "BlockQuote", "Bold", "Italic", "Underline", "Strikethrough", "Subscript", "Superscript",
    "Code", "CodeBlock", "Heading", "Highlight", "FontColor", "FontBackgroundColor", "Image", "ImageCaption", "ImageResize",
    "ImageStyle", "ImageToolbar", "ImageUpload", "ImageInsertViaUrl", "Link", "List", "ListProperties", "Paragraph", "PasteFromOffice",
    "RemoveFormat", "Table", "TableToolbar", "TableProperties", "TableCellProperties", "Indent", "IndentBlock",
    "HorizontalLine", "SpecialCharacters", "SpecialCharactersEssentials", "Alignment", "FindAndReplace", "SelectAll",
  ];
  return {
    licenseKey: "GPL",
    plugins: want.map((n) => CK[n]).filter(Boolean),
    initialData: initial,
    toolbar: {
      items: ["heading", "|", "bold", "italic", "underline", "strikethrough", "code", "subscript", "superscript", "highlight",
        "fontColor", "|", "bulletedList", "numberedList", "outdent", "indent", "alignment", "|", "link", "uploadImage",
        "insertTable", "codeBlock", "blockQuote", "horizontalLine", "|", "findAndReplace", "removeFormat", "undo", "redo"],
      shouldNotGroupWhenFull: false,
    },
    heading: {
      // The names matter beyond the menu: Autoformat makes the hashes of "# " from the
      // digit in the model name, not from the tag. SciLog uses CKEditor's own names,
      // where heading1 is an <h2> -- so one hash writes a heading there, and naming these
      // after their tags instead would quietly ask for two. Same HTML, same posts.
      options: [
        { model: "paragraph", title: "Text", class: "ck-heading_paragraph" },
        { model: "heading1", view: "h2", title: "Heading", class: "ck-heading_heading1" },
        { model: "heading2", view: "h3", title: "Subheading", class: "ck-heading_heading2" },
        { model: "heading3", view: "h4", title: "Minor heading", class: "ck-heading_heading3" },
      ],
    },
    image: {
      // fixed sizes in pixels, set with the mouse or the size menu: shown at
      // that size everywhere, only ever shrunk to fit a narrow screen
      resizeUnit: "px",
      resizeOptions: [
        { name: "resizeImage:original", value: null, label: "Original size" },
        { name: "resizeImage:300", value: "300", label: "300 px" },
        { name: "resizeImage:500", value: "500", label: "500 px" },
        { name: "resizeImage:800", value: "800", label: "800 px" },
      ],
      toolbar: ["imageStyle:inline", "imageStyle:alignBlockLeft", "imageStyle:block", "imageStyle:alignBlockRight",
        "imageStyle:wrapText", "|", "resizeImage", "|", "toggleImageCaption", "imageTextAlternative"],
    },
    table: { contentToolbar: ["tableColumn", "tableRow", "mergeTableCells", "tableProperties", "tableCellProperties"] },
    link: { defaultProtocol: "https://", addTargetToExternalLinks: true },
    codeBlock: {
      languages: [
        { language: "python", label: "Python" }, { language: "bash", label: "Bash" }, { language: "plaintext", label: "Text" },
        { language: "json", label: "JSON" }, { language: "yaml", label: "Yaml" }, { language: "cpp", label: "C++" },
        { language: "matlab", label: "MATLAB" }, { language: "julia", label: "Julia" }, { language: "html", label: "HTML" },
      ],
    },
    placeholder: "Write here. Paste or drop images: they are uploaded at once.",
  };
}

// -- heading levels from the outline ----------------------------------------------------------

async function setHeading(logbook, postId, index, level) {
  return writeApi(`/api/heading/${postId}`, "POST", { logbook, index, level });
}
