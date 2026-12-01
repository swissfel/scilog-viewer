// SciLog viewer: the headings of all posts as one table of contents, nested by
// level across posts (a heading in a later post continues the structure of the
// earlier ones). Optionally with the days in between and the posts that have no
// heading. Click jumps there; the entry being read is marked.
"use strict";

const hdState = {
  on: false,
  dates: storageGet("eco-scilog-outline-dates") !== "off",
  loose: storageGet("eco-scilog-outline-loose") === "on",
  collapsed: new Set(),
  observer: null,
  at: null,      // the post being read: its line is marked again after every redraw
};

function setHeadingsPane(on) { hdState.on = on; renderHeadings(); }

// headsOf (app.js) reads a post's headings once and keeps them: this pane is drawn again
// with every piece of a long logbook, and the html of every post with it.
function headingsOf(p) { return headsOf(p).filter((h) => h.text); }

// The post being written, while the editor is open (headctx.js): its headings are shown at
// the place it goes to -- {heads: [{level, text}], postId (edited), near: {id, where}} -- so
// the outline grows while it is typed.
function setDraftOutline(draft) {
  hdState.draft = draft;
  clearTimeout(hdState.draftTimer);
  hdState.draftTimer = setTimeout(() => {
    renderHeadings();
    const row = $("#headings").querySelector(".hd-draft.hd-here") || $("#headings").querySelector(".hd-draft");
    if (row && !$("#headings").matches(":hover")) row.scrollIntoView({ block: "nearest" });
  }, 250);
}

function headingItems() {
  const items = [], stack = [];
  const draft = hdState.draft;
  let at = draft ? state.posts.length : -1;
  if (draft && (draft.postId || draft.near)) {
    const id = draft.postId || draft.near.id, i = state.posts.findIndex((p) => p.id === id);
    if (i >= 0) at = i + (draft.near && draft.near.where !== "before" ? 1 : 0);
  }
  const draftItems = () => (draft.heads || []).map((h, i) => ({ ...h, draft: true, key: `draft:${i}` }));
  for (let n = 0; n <= state.posts.length; n++) {
    const p = state.posts[n];
    let list = [];
    if (n === at) list = draftItems();
    if (p && !(draft && draft.postId === p.id)) {
      const hs = headingsOf(p);
      list = list.concat(hs.length ? hs.map((h) => ({ ...h, post: p, key: `${p.id}:${h.index}` }))
        : hdState.loose ? [{ level: 7, text: p.title || "(no title)", post: p, key: p.id, loose: true }] : []);
    }
    for (const it of list) {
      while (stack.length && stack[stack.length - 1].level >= it.level) stack.pop();
      it.depth = stack.length;
      it.parent = stack[stack.length - 1] || null;
      if (it.parent) it.parent.hasChildren = true;
      if (!it.loose) stack.push(it);
      items.push(it);
    }
  }
  return items;
}

function renderHeadings() {
  const box = $("#headings");
  if (!hdState.on) {
    if (hdState.observer) { hdState.observer.disconnect(); hdState.observer = null; }
    box.replaceChildren();
    return;
  }
  const toggle = (key, label, title) => el("button", { class: `hd-opt${hdState[key] ? " on" : ""}`, title,
    onclick: () => { hdState[key] = !hdState[key]; storageSet(`eco-scilog-outline-${key}`, hdState[key] ? "on" : "off"); renderHeadings(); } }, label);
  const frag = document.createDocumentFragment();
  // the options stay at the top right, in the day line stuck there (a zero-height sticky strip)
  frag.append(el("div", { class: `hd-opts${hdState.dates ? "" : " no-dates"}` }, el("span", { class: "hd-opts-row" },
    toggle("dates", "📅", "Days and times between the headings: on/off"),
    toggle("loose", "¶", "Also the posts without heading (under the heading before them): on/off"),
    el("button", { class: "hd-opt", title: "Fold everything to the top level / unfold all", onclick: () => {
      const items = headingItems();
      if (hdState.collapsed.size) hdState.collapsed.clear();
      else items.filter((i) => i.hasChildren && i.depth === 0).forEach((i) => hdState.collapsed.add(i.key));
      renderHeadings();
    } }, "⇕"))));
  const items = headingItems();
  if (!items.length) frag.append(el("p", { class: "hint", text: "No post here has a heading. Headings (H1–H3 in the editor) make this table of contents; ⤓ on a post inserts one after it." }));
  let day = null;
  const hidden = (it) => { for (let a = it.parent; a; a = a.parent) if (hdState.collapsed.has(a.key)) return true; return false; };
  for (const it of items) {
    if (hidden(it)) continue;
    if (it.draft) {   // the post being written
      const row = el("div", { class: `hd-item hd-l${it.level} hd-draft${it.here ? " hd-here" : ""}`, title: `${it.text}\n(being written)`,
        onclick: () => window.ecoEditor && window.ecoEditor.editing.view.focus() },
        el("span", { class: "hd-fold" }), el("span", { class: "hd-text", text: it.text }), el("span", { class: "hd-time", text: "✎" }));
      row.style.paddingLeft = `${4 + it.depth * 14}px`;
      frag.append(row);
      continue;
    }
    const p = it.post;
    if (hdState.dates && dayKey(p.t) !== day) {
      day = dayKey(p.t);
      frag.append(el("div", { class: "hd-date", onclick: () => jumpTo(document.querySelector(`#flow .day[data-day="${day}"]`)) }, dayTitle(p.t)));
    }
    const fold = it.hasChildren ? el("span", { class: "hd-fold", text: hdState.collapsed.has(it.key) ? "▸" : "▾",
      onclick: (ev) => { ev.stopPropagation(); hdState.collapsed.has(it.key) ? hdState.collapsed.delete(it.key) : hdState.collapsed.add(it.key); renderHeadings(); } })
      : el("span", { class: "hd-fold" });
    const row = el("div", { class: `hd-item hd-l${Math.min(it.level, 7)}${it.loose ? " hd-loose" : ""}`, "data-post": p.id, title: `${it.text}\n${fullDate(p.t)} ${clock(p.t)} · ${shortName(p.author)}`,
      onclick: () => it.loose ? jumpToPost(p.id) : (revealInOutline(p.id), jumpTo(document.getElementById(`h-${p.id}-${it.index}`), true)) },
      fold, el("span", { class: "hd-text", text: it.text }), ...(it.index === 0 || it.loose ? postMarks(p) : []),
      hdState.dates ? el("span", { class: "hd-time", text: clock(p.t) }) : null);
    row.style.paddingLeft = `${4 + it.depth * 14}px`;
    frag.append(row);
  }
  box.replaceChildren(frag);
  // mark what is being read (the same watch across redraws: the posts in view stay in view)
  markHeading(hdState.at, false);   // the line being read, after a redraw
  if (!hdState.observer) hdState.observer = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) markHeading((hdState.at = e.target.dataset.id), true);
  }, { root: $("#flow"), rootMargin: "-10% 0px -80% 0px" });
  document.querySelectorAll("#flow .post").forEach((p) => hdState.observer.observe(p));
}

// the line of the post being read, or -- a post without a heading -- the heading before it
function markHeading(id, follow) {
  if (!id) return;
  const box = $("#headings");
  let rows = box.querySelectorAll(`.hd-item[data-post="${id}"]`);
  if (!rows.length) {
    const i = state.posts.findIndex((p) => p.id === id);
    for (let k = i - 1; k >= 0 && !rows.length; k--) rows = box.querySelectorAll(`.hd-item[data-post="${state.posts[k].id}"]`);
    rows = rows.length ? [rows[rows.length - 1]] : [];
  }
  box.querySelectorAll(".hd-item.current").forEach((r) => r.classList.remove("current"));
  rows.forEach((r) => r.classList.add("current"));
  if (follow && rows[0] && !box.matches(":hover")) rows[0].scrollIntoView({ block: "nearest" });
}

// the pane shown first: this one, unless another was chosen last time
{
  const pane = storageGet("eco-scilog-pane");
  setPane(pane === "outline" || pane === "map" ? pane : "headings");
}
