// SciLog viewer: where a heading lands. While the caret is in a heading of the post being
// written, a card floats above it with the outline around that place -- the headings it
// comes under (across posts, as the outline pane nests them), the last ones beside it and
// the next one after it -- with the heading itself in it as a field, at its depth: typed
// there or in the editor, ◀ ▶ (or Alt+Shift+←/→) move it a level up or down, and each
// level says in words where it would put it. Pointing at a level (also in the toolbar's
// heading menu) shows its place first. The card goes again when the caret leaves the
// heading, can be dragged out of the way (it then stays there), and "☰ Outline" in the
// editor's title bar shows it on purpose anywhere. The outline pane shows the post's
// headings at its place while it is written (headings.js setDraftOutline).
"use strict";

// the editor's heading names and the tags they write (editorConfig in editor.js):
// SciLog's "heading1" is an <h2>, and one hash ("# ") makes it
const HC_MODELS = { heading1: 2, heading2: 3, heading3: 4 };
const HC_LEVELS = [2, 3, 4];
const HC_NAMES = { 2: "Heading", 3: "Subheading", 4: "Minor heading" };
const hcModelOf = (level) => Object.keys(HC_MODELS).find((m) => HC_MODELS[m] === level);
const hcHashes = (level) => "#".repeat(level - 1);
const HC_MAX_ROWS = 10;

// -- the outline at one place (no DOM: tests/test_headctx.mjs) --------------------------------

// The headings open at the end of `before` ([{level, text, ...}] in order): for each one,
// the ones beside it that came earlier (same parent). [{node, earlier: [nodes]}], top first.
function hcChain(before) {
  const root = { level: 0, children: [] }, stack = [root];
  for (const h of before) {
    while (stack.length > 1 && stack[stack.length - 1].level >= h.level) stack.pop();
    const node = { ...h, children: [] };
    stack[stack.length - 1].children.push(node);
    stack.push(node);
  }
  return stack.slice(1).map((node, i) => ({ node, earlier: stack[i].children.slice(0, -1) }));
}

// What a heading of `level` at this place would be: under which heading, after which one.
function hcPlace(chain, level) {
  let parent = null, prev = null;
  for (const c of chain) {
    if (c.node.level < level) { parent = c.node; prev = null; }
    else if (!prev) prev = c.node;
  }
  const depth = chain.filter((c) => c.node.level < level).length;
  const skips = parent ? level - parent.level > 1 : chain.length > 0 && level > Math.min(...chain.map((c) => c.node.level));
  return { parent, prev, depth, skips };
}

function hcQuote(text, n = 34) { return `“${text.length > n ? `${text.slice(0, n - 1)}…` : text}”`; }

function hcDescribe(chain, level) {
  const { parent, prev, skips } = hcPlace(chain, level);
  // beside a heading of the same level, or after a deeper one (which it then closes)
  let words = prev ? `${prev.level === level ? "next to" : "after"} ${hcQuote(prev.text)}`
    : parent ? `first inside ${hcQuote(parent.text)}` : "a new top section";
  if (prev && parent) words += ` in ${hcQuote(parent.text, 22)}`;
  return { words, skips };
}

// The rows of the card: the open headings with a few of the ones beside them (fewer the
// higher up, when space is short), the line being written, and the next heading after it.
// `level` is the line's heading level, or 0 for text (it is then drawn below the deepest).
function hcRows(before, level, next) {
  const chain = hcChain(before);
  const room = HC_MAX_ROWS - chain.length - 1 - (next ? 1 : 0);
  const keep = chain.map(() => 2);
  const count = () => chain.reduce((n, c, i) => n + Math.min(keep[i], c.earlier.length) + (c.earlier.length > keep[i] ? 1 : 0), 0);
  for (let k = 2; k > 0 && count() > room; k--) {
    for (let i = 0; i < chain.length && count() > room; i++) if (keep[i] >= k) keep[i] = k - 1;
  }
  const rows = [];
  chain.forEach((c, depth) => {
    const shown = c.earlier.slice(c.earlier.length - Math.min(keep[depth], c.earlier.length));
    const hidden = c.earlier.length - shown.length;
    if (hidden) rows.push({ kind: "more", depth, text: `… ${hidden} earlier` });
    for (const s of shown) rows.push({ kind: "beside", depth, node: s, text: s.text, level: s.level });
    rows.push({ kind: "open", depth, node: c.node, text: c.node.text, level: c.node.level });
  });
  const here = level ? hcPlace(chain, level).depth : chain.length;
  rows.push({ kind: "here", depth: here, level });
  if (next) {
    const opened = level ? [...chain.filter((c) => c.node.level < level).map((c) => c.node.level), level] : chain.map((c) => c.node.level);
    const depth = opened.filter((l) => l < next.level).length;
    rows.push({ kind: "next", depth, node: next, text: next.text, level: next.level, inside: !!level && next.level > level });
  }
  return rows;
}

// -- the card in the editor ------------------------------------------------------------------

// `where`: {postId} (editing: the post's place), {near: {id, where}} (inserted), or {} (at the end)
function attachHeadingContext(editor, dialog, where = {}) {
  const posts = (typeof state !== "undefined" && state.posts) || [];
  let at = posts.length;
  if (where.postId) { const i = posts.findIndex((p) => p.id === where.postId); if (i >= 0) at = i; }
  else if (where.near) { const i = posts.findIndex((p) => p.id === where.near.id); if (i >= 0) at = i + (where.near.where === "before" ? 0 : 1); }
  const fromPosts = (list) => list.flatMap((p) => p.id === where.postId ? [] : headsOf(p).filter((h) => h.text).map((h) => ({ ...h, post: p })));
  const outlineBefore = fromPosts(posts.slice(0, at));
  const outlineAfter = fromPosts(posts.slice(at, at + 40));

  // the heading itself, written here or in the editor (the two are kept the same)
  const input = el("input", { class: "hc-input", type: "text", spellcheck: "true", "aria-label": "The heading's text" });
  const badge = el("span", { class: "hc-badge" });
  const upButton = el("button", { class: "hc-step", title: "One level up (Alt+Shift+←)", onclick: () => step(-1) }, "◀");
  const downButton = el("button", { class: "hc-step", title: "One level down (Alt+Shift+→)", onclick: () => step(+1) }, "▶");
  const hereRow = el("div", { class: "hc-row hc-here" }, upButton, badge, input, downButton);

  const rowsBox = el("div", { class: "hc-rows" });
  const levelsBox = el("div", { class: "hc-levels" });
  const followButton = el("button", { class: "hc-follow", title: "Back above the heading", onclick: () => { placed = null; storageSet("eco-scilog-headctx-place", ""); update(); } }, "⤒");
  const closeButton = el("button", { title: "Hide (it comes back on the next heading)", onclick: () => { manual = false; dismissed = caretBlock(); update(); } }, "✕");
  const title = el("span", { class: "hc-title" });
  const head = el("div", { class: "hc-head", title: "Drag to move it out of the way" },
    el("span", { class: "hc-grip", text: "⠿" }), title, el("span", { class: "spacer" }), followButton, closeButton);
  const card = el("div", { class: "hc-card", role: "complementary", "aria-label": "The heading's place in the outline" }, head, rowsBox, levelsBox);
  card.hidden = true;
  dialog.append(card);
  // a click on the card leaves the caret where it was writing (but the heading's field takes it)
  card.addEventListener("mousedown", (e) => { if (e.target !== input) e.preventDefault(); });

  // the outline here on purpose, also outside a heading: a button in the editor's title bar
  const outlineButton = el("button", { class: "hc-toggle", title: "Where this line is in the outline (it shows by itself on a heading)",
    onmousedown: (e) => e.preventDefault(), onclick: () => { manual = !manual; dismissed = null; update(); } }, "☰ Outline");
  dialog.querySelector(".ed-head .ed-dock")?.before(outlineButton);

  let placed = null;     // {x, y} from the dialog's top left, once dragged
  try { placed = JSON.parse(storageGet("eco-scilog-headctx-place") || "null"); } catch (e) { placed = null; }
  let preview = 0;       // a level pointed at
  let manual = false;    // shown on purpose
  let dismissed = null;  // the heading it was closed on
  let typing = false;    // the heading's field has the focus

  // the top-level block the caret is in
  function caretBlock() {
    const sel = editor.model.document.selection;
    const picked = sel.getSelectedElement();
    const pos = sel.getFirstPosition();
    if (!pos) return null;
    const anc = picked && picked.parent && picked.parent.is("rootElement") ? [picked.parent, picked] : [...pos.getAncestors(), pos.parent];
    return anc[1] && anc[1].parent && anc[1].parent.is("rootElement") ? anc[1] : null;
  }
  const textOf = (element) => {
    let s = "";
    for (const { item } of editor.model.createRangeIn(element)) if (item.is("$textProxy")) s += item.data;
    return s;
  };
  function draftHeads(block) {
    const before = [], after = [], all = [];
    for (const child of editor.model.document.getRoot().getChildren()) {
      const level = HC_MODELS[child.name];
      if (!level) continue;
      const text = textOf(child).trim();
      if (child !== block && text) (block && child.index < block.index ? before : after).push({ level, text, draft: true });
      if (text || child === block) all.push({ level, text: text || "(heading)", here: child === block });
    }
    return { before, after, all };
  }

  function setLevel(level) {
    editor.execute("heading", { value: level ? hcModelOf(level) : "paragraph" });
    if (!typing) editor.editing.view.focus();
    update();
  }
  function step(by) {
    const block = caretBlock();
    const level = block && HC_MODELS[block.name];
    if (!level) return false;
    const to = Math.max(HC_LEVELS[0], Math.min(HC_LEVELS[HC_LEVELS.length - 1], level + by));
    if (to !== level) setLevel(to);
    return true;
  }

  // the field writes into the heading; Enter or Escape goes back to the editor, at its end
  input.addEventListener("focus", () => { typing = true; });
  input.addEventListener("blur", () => { typing = false; update(); });
  input.addEventListener("input", () => {
    const block = caretBlock();
    if (!block || !HC_MODELS[block.name]) return;
    editor.model.change((writer) => {
      writer.remove(writer.createRangeIn(block));
      if (input.value) writer.insertText(input.value, block, 0);
      writer.setSelection(block, "end");
    });
  });
  input.addEventListener("keydown", (e) => {
    if (e.altKey && e.shiftKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); step(e.key === "ArrowLeft" ? -1 : 1); return; }
    if (e.key === "Enter" || e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();   // Escape would close the editor
      const block = caretBlock();
      if (block) editor.model.change((writer) => writer.setSelection(block, "end"));
      editor.editing.view.focus();
    }
  });

  function jumpToHead(node) {
    if (node && node.post && typeof jumpTo === "function") jumpTo(document.getElementById(`h-${node.post.id}-${node.index}`), true);
  }

  function outlineRow(r) {
    const row = el("div", { class: `hc-row hc-${r.kind}` });
    row.style.paddingLeft = `${6 + r.depth * 14}px`;
    if (r.kind === "here") {   // outside a heading (shown on purpose)
      row.append(el("span", { class: "hc-mark", text: "✎ " }), el("span", { class: "hc-text", text: "you are writing here" }));
      return row;
    }
    if (r.level) row.append(el("span", { class: "hc-lv", text: `h${r.level}` }));
    row.append(el("span", { class: "hc-text", text: r.text }));
    if (r.kind === "next") row.append(el("span", { class: "hc-note", text: r.inside ? "next · comes inside it" : "next" }));
    if (r.node && r.node.post) {
      row.title = `${r.text}\n${fullDate(r.node.post.t)} ${clock(r.node.post.t)}`;
      row.classList.add("hc-link");
      row.addEventListener("click", () => jumpToHead(r.node));
    } else if (r.node && r.node.draft) row.title = `${r.text}\n(in this post)`;
    return row;
  }

  function draw(block) {
    const level = block ? HC_MODELS[block.name] || 0 : 0;
    const shown = preview || level;
    const draft = draftHeads(block);
    const before = [...outlineBefore, ...draft.before];
    const next = draft.after[0] || outlineAfter[0] || null;
    const rows = hcRows(before, shown, next);
    const chain = hcChain(before);
    title.textContent = level ? `${HC_NAMES[shown]} · <h${shown}>` : "Outline here";

    // the rows around the heading's own row, which stays in place (its field keeps the focus)
    if (level) {
      const r = rows.find((x) => x.kind === "here");
      hereRow.style.paddingLeft = `${6 + r.depth * 14}px`;
      hereRow.classList.toggle("hc-preview", !!preview && preview !== level);
      badge.textContent = hcHashes(shown);
      badge.title = `${HC_NAMES[shown]} (<h${shown}>), typed as "${hcHashes(shown)} " at the start of a line`;
      upButton.disabled = level <= HC_LEVELS[0];
      downButton.disabled = level >= HC_LEVELS[HC_LEVELS.length - 1];
      if (!typing) input.value = textOf(block);
      if (hereRow.parentNode !== rowsBox) rowsBox.append(hereRow);
      for (const c of [...rowsBox.children]) if (c !== hereRow) c.remove();
      let seen = false;
      for (const r2 of rows) {
        if (r2.kind === "here") { seen = true; continue; }
        if (seen) rowsBox.append(outlineRow(r2)); else rowsBox.insertBefore(outlineRow(r2), hereRow);
      }
    } else {
      rowsBox.replaceChildren(...rows.map(outlineRow));
    }

    // the levels, in words
    levelsBox.replaceChildren(
      el("div", { class: "hc-ask", text: level ? "Level:" : "Make this line a heading:" }),
      ...HC_LEVELS.map((l) => {
        const d = hcDescribe(chain, l);
        return el("button", { class: `hc-level${l === level ? " on" : ""}${d.skips ? " skips" : ""}`,
          title: `${HC_NAMES[l]} (<h${l}>, typed as "${hcHashes(l)} " at the start of a line)${d.skips ? "\nskips a level: there is no heading one level above it here" : ""}`,
          onmouseenter: () => { preview = l; update(); }, onmouseleave: () => { preview = 0; update(); },
          onclick: () => setLevel(l === level ? 0 : l) },
        el("span", { class: "hc-hash", text: hcHashes(l) }), el("span", { class: "hc-name", text: HC_NAMES[l] }),
        el("span", { class: "hc-words", text: d.words }), d.skips ? el("span", { class: "hc-skip", text: "skips a level" }) : null);
      }),
      level ? el("button", { class: "hc-level hc-totext", onclick: () => setLevel(0) },
        el("span", { class: "hc-hash", text: "¶" }), el("span", { class: "hc-name", text: "Text" }), el("span", { class: "hc-words", text: "not a heading" })) : "");
    followButton.hidden = !placed;
    outlineButton.classList.toggle("active", manual);

    // the outline pane follows what is typed
    if (typeof setDraftOutline === "function") {
      const key = JSON.stringify(draft.all);
      if (key !== lastDraft) { lastDraft = key; setDraftOutline({ heads: draft.all, postId: where.postId, near: where.near }); }
    }
  }
  let lastDraft = null;

  // above the heading, from where it starts; below it where there is no room above; or where it was dragged to
  function position(block) {
    const box = dialog.getBoundingClientRect();
    const w = card.offsetWidth, h = card.offsetHeight;
    let x, y;
    if (placed) {
      x = box.left + placed.x; y = box.top + placed.y;
    } else {
      const editable = editor.ui.getEditableElement();
      const area = dialog.querySelector(".ed-area").getBoundingClientRect();
      const er = editable.getBoundingClientRect();
      let br = er;
      if (block) {
        const view = editor.editing.mapper.toViewElement(block);
        const dom = view && editor.editing.view.domConverter.mapViewToDom(view);
        if (dom) br = dom.getBoundingClientRect();
      }
      // from where the heading starts (CKEditor's own badge sits at the right)
      x = Math.min(br.left + 12, er.right - w - 10);
      y = br.top - h - 6;
      if (y < area.top + 2) y = Math.min(br.bottom + 6, area.bottom - h - 2);
      y = Math.max(area.top + 2, y);
    }
    x = Math.max(box.left + 2, Math.min(x, box.right - w - 2));
    y = Math.max(box.top + 2, Math.min(y, box.bottom - h - 2));
    card.style.left = `${Math.round(x - box.left)}px`;
    card.style.top = `${Math.round(y - box.top)}px`;
  }

  // shown while the caret is in a heading (and the editor has the focus), or on purpose
  function refresh() {
    const block = caretBlock();
    const inHeading = !!(block && HC_MODELS[block.name]);
    if (dismissed && block !== dismissed) dismissed = null;
    const focused = editor.editing.view.document.isFocused || typing || card.matches(":hover");
    const show = !dialog.classList.contains("folded") && dialog.open
      && (manual || (inHeading && focused && !dismissed) || (typing && inHeading));
    if (show) { card.hidden = false; card.classList.toggle("hc-text-mode", !inHeading); draw(block); position(block); }
    else {
      card.hidden = true;
      preview = 0;
      // the outline pane still follows
      if (typeof setDraftOutline === "function") {
        const all = draftHeads(block).all, key = JSON.stringify(all);
        if (key !== lastDraft) { lastDraft = key; setDraftOutline({ heads: all, postId: where.postId, near: where.near }); }
      }
    }
  }

  let queued = false;
  function update() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; if (card.isConnected) refresh(); });
  }

  // dragging it: it stays where it was put (also in the next editor), ⤒ brings it back
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    e.preventDefault();
    head.setPointerCapture(e.pointerId);
    const box = dialog.getBoundingClientRect(), start = card.getBoundingClientRect();
    const dx = e.clientX - start.left, dy = e.clientY - start.top;
    card.classList.add("dragging");
    const move = (ev) => { placed = { x: ev.clientX - dx - box.left, y: ev.clientY - dy - box.top }; position(null); };
    const up = () => {
      head.removeEventListener("pointermove", move);
      head.removeEventListener("pointerup", up);
      card.classList.remove("dragging");
      if (placed) storageSet("eco-scilog-headctx-place", JSON.stringify(placed));
      update();
    };
    head.addEventListener("pointermove", move);
    head.addEventListener("pointerup", up);
  });

  // promote / demote in the editor too, as in Word and LibreOffice
  editor.keystrokes.set("Alt+Shift+ArrowLeft", (data, cancel) => { if (step(-1)) cancel(); });
  editor.keystrokes.set("Alt+Shift+ArrowRight", (data, cancel) => { if (step(+1)) cancel(); });

  // the toolbar's heading menu: pointing at a level shows where it would go
  const menuHover = (e) => {
    const item = e.target.closest && e.target.closest(".ck-heading-dropdown .ck-list__item .ck-button");
    if (!item) return;
    const m = [...item.classList].map((c) => c.replace("ck-heading_", "")).find((c) => c in HC_MODELS || c === "paragraph");
    const want = m ? HC_MODELS[m] || 0 : 0;
    if (want !== preview) { preview = want; update(); }
  };
  const menuLeave = (e) => { if (preview && e.target.closest && e.target.closest(".ck-heading-dropdown .ck-dropdown__panel")) { preview = 0; update(); } };
  document.addEventListener("mouseover", menuHover);
  document.addEventListener("mouseout", menuLeave);

  editor.model.document.selection.on("change:range", update);
  editor.model.document.on("change:data", update);
  editor.editing.view.document.on("change:isFocused", update);
  editor.ui.on("update", update);
  card.addEventListener("mouseleave", update);
  dialog.querySelector(".ed-area").addEventListener("scroll", update, { passive: true });
  window.addEventListener("resize", update);
  const resized = new ResizeObserver(update);
  resized.observe(dialog);
  update();

  return {
    card, update,
    destroy() {
      document.removeEventListener("mouseover", menuHover);
      document.removeEventListener("mouseout", menuLeave);
      window.removeEventListener("resize", update);
      resized.disconnect();
      card.remove();
      outlineButton.remove();
      if (typeof setDraftOutline === "function") setDraftOutline(null);
    },
  };
}

if (typeof module !== "undefined") module.exports = { hcChain, hcPlace, hcDescribe, hcRows };
