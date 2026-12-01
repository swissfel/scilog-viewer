// SciLog viewer: SciLog's own views -- the dashboard layouts SciLog's
// page offers for a logbook. SciLog's page can only add views, so old copies
// pile up under the same name; here they are listed side by side, told apart
// (what differs between views of the same name), and can be renamed,
// changed (panel titles, tags, the other logbooks a panel shows) or deleted.
// The server keeps a copy of every view before it changes or deletes it.
// The view being shown comes first, then SciLog's order (the first of those is the one SciLog's
// page opens); any view can be shown from here (app.js applies it). Who can see and who can
// change each view is set from a menu on it; a new view is made from SciLog's default layout
// or as a copy of another; and any view can be made the one SciLog opens first.
"use strict";

async function openViewsDialog() {
  document.getElementById("views-dialog")?.remove();
  const dialog = el("dialog", { id: "views-dialog" });
  const list = el("div", { class: "vw-list" }, el("p", { class: "hint", text: "Loading SciLog's views ..." }));
  const note = el("div", { class: "ed-foot vw-note" });
  dialog.append(
    el("div", { class: "ed-head" }, el("strong", { text: `SciLog views of ${state.logbook.name}` }), el("span", { class: "spacer" }),
      el("button", { class: "vw-new-btn", title: "A new view: SciLog's default layout or a copy of one of these", onclick: () => newViewForm(list) }, "＋ New view"),
      el("button", { title: "Close", onclick: () => dialog.close() }, "✕")),
    list, note);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  await loadViews(list, note);
}

const viewsState = { views: [], reload: null };

async function loadViews(list, note) {
  viewsState.reload = () => loadViews(list, note);
  let data;
  try { data = await api(`/api/views?logbook=${state.logbook.id}`); }
  catch (e) { list.replaceChildren(el("p", { class: "hint bad", text: `SciLog's views could not be read: ${e.message}` })); return; }
  note.replaceChildren(data.can_edit
    ? el("span", { text: "Changes apply in SciLog for everyone who uses this logbook. A copy of each view is kept on this computer before it is changed or deleted." })
    : el("span", {}, "Read only: writing to this logbook is off. ", el("button", { onclick: () => askToAllowWriting().then(() => loadViews(list, note)) }, "✎ Allow writing here")));
  viewsState.views = data.views;
  viewsState.data = data;
  setScilogViews(data.views);   // the menu and the flow follow what was changed here
  const current = state.view.startsWith("sv:") ? state.view.slice(3) : null;
  const bar = el("div", { class: "vw-now" }, el("span", { class: "vw-label", text: "Showing now:" }), el("strong", { text: viewLabel() }),
    current ? null : el("span", { class: "vw-none", text: " — the viewer's own filter, not one of SciLog's views" }),
    current ? el("button", { onclick: () => { chooseView("all"); } }, "Show all posts instead") : null);
  const first = data.views[0]?.on === "logbook" ? data.views[0] : null;   // the one SciLog's page opens
  if (first) bar.append(el("span", { class: "vw-opens" }, "· SciLog's page opens ", el("strong", { text: `“${first.name}”` }), " first"));
  if (!data.views.length) { list.replaceChildren(bar, el("p", { class: "hint", text: "SciLog has no views for this logbook." })); return; }
  const byName = new Map();
  for (const v of data.views) byName.set(v.name, [...(byName.get(v.name) || []), v]);
  const names = new Map(data.logbooks.map((l) => [l.id, l.name]));
  const frag = document.createDocumentFragment();
  frag.append(el("p", { class: "vw-intro", text: `${data.views.length} views` +
    ([...byName.values()].some((g) => g.length > 1) ? `; ${[...byName.values()].filter((g) => g.length > 1).length} names are used more than once` : "") +
    (current ? ". The one shown now first, then in SciLog's order." : ", in SciLog's order: this logbook's own, then the location's, oldest first.") }));
  const ordered = [...data.views.filter((v) => v.id === current), ...data.views.filter((v) => v.id !== current)];
  for (const v of ordered) frag.append(viewCard(v, byName.get(v.name).filter((o) => o.id !== v.id), data, names, () => loadViews(list, note), v === first));
  list.replaceChildren(bar, frag);
}

// show a view in the flow (and keep the choice), and mark it here
function chooseView(choice) {
  const select = $("#view");
  select.value = choice;
  if (select.value !== choice) return;   // not in the menu (e.g. a view just deleted)
  setView(choice);
  viewsState.reload?.();
}

const isMe = (g) => g === state.me.email || g === shortName(state.me.email);

// who can read a view: SciLog's read list when it gives one, else what follows from where it hangs
function visibleTo(v) {
  if (v.read && v.read.length) {
    if (v.read.length === 1 && isMe(v.read[0])) return { text: "visible to you only", title: "SciLog's read list for this view: you alone" };
    if (v.read.includes("any-authenticated-user")) return { text: "visible to everyone logged in", title: `SciLog's read list for this view: ${v.read.join(", ")}` };
    return { text: `visible to ${v.read.join(", ")}`, title: `SciLog's read list for this view (readACL): ${v.read.join(", ")}` +
      (v.personal ? ". Though called personal, it is not private." : "") };
  }
  return v.on === "logbook"
    ? { text: "visible to this logbook's readers", title: "SciLog gives no read list for this view (an older one" + (v.owner ? `, owner ${v.owner}` : "") + "); it belongs to this logbook, so whoever can read the logbook can see it" }
    : { text: "visible to the whole location", title: "SciLog gives no read list for this view; it belongs to the location, so everyone who can read the location can see it" };
}

function made(v) { return v.created ? `${fullDate(v.created)} ${clock(v.created)}` : "?"; }
function logbookName(names, id) { return names.get(id) || `${id.slice(0, 6)}… (not readable for you)`; }

// what tells two views of the same name apart, in words
function viewDifferences(v, other, names) {
  const out = [];
  const n = Math.max(v.panels.length, other.panels.length);
  if (v.panels.length !== other.panels.length) out.push(`${v.panels.length} panels, the other ${other.panels.length}`);
  for (let i = 0; i < n; i++) {
    const a = v.panels[i], b = other.panels[i];
    if (!a || !b) continue;
    const label = a.title || a.type || `panel ${i + 1}`;
    if (a.type !== b.type) out.push(`${label}: a ${a.type} panel, the other a ${b.type} panel`);
    if (a.title !== b.title) out.push(`${label}: titled "${a.title}", the other "${b.title}"`);
    const mine = new Set(a.logbooks.map((l) => l.id)), theirs = new Set(b.logbooks.map((l) => l.id));
    const more = [...mine].filter((x) => !theirs.has(x)), fewer = [...theirs].filter((x) => !mine.has(x));
    if (more.length) out.push(`${label}: shows ${more.length} logbook${more.length > 1 ? "s" : ""} the other does not (${more.map((x) => logbookName(names, x)).join(", ")})`);
    if (fewer.length) out.push(`${label}: lacks ${fewer.length} logbook${fewer.length > 1 ? "s" : ""} the other shows (${fewer.map((x) => logbookName(names, x)).join(", ")})`);
    for (const key of ["tags", "excludeTags"]) {
      if (a[key].join(",") !== b[key].join(",")) out.push(`${label}: ${key === "tags" ? "tags" : "hidden tags"} ${a[key].join(", ") || "none"}, the other ${b[key].join(", ") || "none"}`);
    }
    if (String(a.size) !== String(b.size) || String(a.at) !== String(b.at)) out.push(`${label}: placed or sized differently`);
  }
  return out;
}

// which choice of the "who can see / change it" menus a view's lists are, or null
function accessChoice(list, data, kind) {
  if (!list) return null;
  const a = data.access || {}, same = (x, y) => x && x.length === y.length && x.every((g) => y.includes(g));
  if (list.length === 1 && isMe(list[0])) return "me";
  if (kind === "read" && list.includes(a.everyone)) return "everyone";
  if (same(kind === "read" ? a.logbook_read : a.logbook_edit, list)) return "logbook";
  return null;
}

// the two menus: who can see it, who can change it
function accessRows(v, data, reload) {
  const a = data.access || {};
  const groups = (l) => (l || []).join(", ") || "?";
  const menus = [
    ["read", "Who can see it:", v.read, [["me", "Only me"], ["logbook", `This logbook's readers (${groups(a.logbook_read)})`],
      ["everyone", "Everyone logged in to SciLog (any PSI account)"]],
     "SciLog allows this to whoever may change the view"],
    ["edit", "Who can change it:", v.edit, [["me", "Only me"], ["logbook", `This logbook's writers (${groups(a.logbook_edit)})`]],
     "SciLog allows this only to the view's admin groups"],
  ];
  return menus.map(([kind, label, list, options, rule]) => {
    const now = accessChoice(list, data, kind);
    const select = el("select", { class: "vw-access", "data-kind": kind, title: `${rule}. Now: ${list ? list.join(", ") : "not set (an older view: SciLog decides by where it belongs)"}` },
      now ? null : el("option", { value: "", text: list ? `As set now: ${groups(list)}`
        : kind === "read" ? "Not set (older view): whoever can read the logbook" : "Not given by SciLog: as for the logbook" }),
      ...options.map(([value, text]) => el("option", { value, text })));
    select.value = now || "";
    if (!data.can_edit) select.disabled = true;
    select.onchange = async () => {
      const choice = select.value, text = options.find((o) => o[0] === choice)?.[1];
      if (!choice || !confirm(`${kind === "read" ? "Who can see" : "Who can change"} the view "${v.name}" in SciLog: ${text}?` +
          (kind === "read" && choice === "me" ? "\n\nOthers will no longer see it in SciLog's page." : "") +
          "\n\nA copy of the view is kept on this computer first.")) { select.value = now || ""; return; }
      try {
        await writeApi(`/api/view/${v.id}/access`, "POST", { logbook: state.logbook.id, version: v.version, [kind]: choice });
        toast(`"${v.name}": ${kind === "read" ? "who can see it" : "who can change it"} changed in SciLog`);
        reload();
      } catch (e) { toast(`Not changed: ${e.message}`); select.value = now || ""; }
    };
    return el("div", { class: "vw-row vw-access-row" }, el("span", { class: "vw-label", text: label }), select);
  });
}

// "＋ New view": a name, what it starts from, who can see it
function newViewForm(list) {
  const data = viewsState.data;
  if (!data) return;
  if (!data.can_edit) { allowThenReload(); return; }
  list.querySelector(".vw-newform")?.remove();
  const name = el("input", { class: "vw-name", placeholder: "Name of the new view", value: "" });
  const from = el("select", {}, el("option", { value: "", text: "SciLog's default layout (tasks beside the logbook)" }),
    ...data.views.map((v) => el("option", { value: v.id, text: `a copy of “${v.name}” (${made(v)})` })));
  const read = el("select", {}, el("option", { value: "logbook", text: "This logbook's readers" }), el("option", { value: "me", text: "Only me" }),
    el("option", { value: "everyone", text: "Everyone logged in to SciLog" }));
  const form = el("section", { class: "vw-card vw-newform" },
    el("div", { class: "vw-row" }, el("span", { class: "vw-label", text: "New view:" }), name),
    el("div", { class: "vw-row" }, el("span", { class: "vw-label", text: "Start from:" }), from),
    el("div", { class: "vw-row" }, el("span", { class: "vw-label", text: "Who can see it:" }), read),
    el("p", { class: "vw-hint plain", text: "SciLog's page lists a new view last; “⤒ Make SciLog open this first” puts it on top." }),
    el("div", { class: "vw-actions" }, el("button", { onclick: () => form.remove() }, "Cancel"), el("span", { class: "spacer" }),
      el("button", { class: "primary", onclick: async () => {
        try {
          const made = await writeApi("/api/view/new", "POST", { logbook: state.logbook.id, name: name.value, from: from.value || null, read: read.value });
          toast(`View "${made.name}" made in SciLog`);
          viewsState.reload?.();
        } catch (e) { toast(`Not made: ${e.message}`); }
      } }, "Make view")));
  list.prepend(form);
  name.focus();
}

// a copy of a view under a new name (SciLog lists it last)
async function copyView(v) {
  const name = prompt(`Name of the copy of "${v.name}":`, `${v.name} (copy)`);
  if (!name) return;
  try {
    await writeApi("/api/view/new", "POST", { logbook: state.logbook.id, name, from: v.id, read: accessChoice(v.read, viewsState.data, "read") || "logbook" });
    toast(`Copy "${name}" made in SciLog`);
    viewsState.reload?.();
  } catch (e) { toast(`Not copied: ${e.message}`); }
}

// SciLog's page opens a logbook's oldest view: this one trades places (name, panels) with it
async function makeFirst(v, first) {
  if (!confirm(`Make SciLog's page open "${v.name}" first?\n\nSciLog opens the oldest view of a logbook, so "${v.name}" and "${first.name}" ` +
      `trade their names and panels. Who can see and change them stays with their places: the first place is ${visibleTo(first).text}.` +
      "\n\nCopies of both are kept on this computer first.")) return;
  try {
    const r = await writeApi(`/api/view/${v.id}/first`, "POST", { logbook: state.logbook.id, version: v.version });
    // the view chosen here follows its panels to their new place
    if (state.view === `sv:${r.moved}`) { state.view = `sv:${r.first}`; rememberView(state.view); }
    else if (state.view === `sv:${r.first}`) { state.view = `sv:${r.moved}`; rememberView(state.view); }
    toast(`SciLog's page now opens "${v.name}" first`);
    viewsState.reload?.();
  } catch (e) { toast(`Not changed: ${e.message}`); }
}

function viewCard(v, sameName, data, names, reload, opensFirst = false) {
  const editable = data.can_edit;
  const changes = { panels: new Map() };
  const save = el("button", { class: "primary", disabled: "" }, "Save changes");
  const dirty = () => save.removeAttribute("disabled");
  const panelChange = (i) => { if (!changes.panels.has(i)) changes.panels.set(i, { index: i }); return changes.panels.get(i); };

  const nameInput = el("input", { class: "vw-name", value: v.name, title: "The name SciLog's page shows" });
  if (!editable) nameInput.setAttribute("readonly", "");
  nameInput.oninput = () => { changes.name = nameInput.value; dirty(); };

  const isCurrent = state.view === `sv:${v.id}`;
  const seen = visibleTo(v);
  const badges = el("span", { class: "vw-badges" },
    isCurrent ? el("span", { class: "vw-badge now", text: "shown now" }) : null,
    opensFirst ? el("span", { class: "vw-badge first", text: "SciLog opens this first", title: "SciLog's page opens a logbook's oldest view" }) : null,
    el("span", { class: "vw-badge seen", text: seen.text, title: seen.title }),
    el("span", { class: "vw-badge", text: `made ${made(v)}`, title: `id ${v.id}` }),
    el("span", { class: "vw-badge", text: v.on === "logbook" ? "this logbook" : "the whole location" }),
    v.owner ? el("span", { class: "vw-badge", text: `owner ${v.owner}` }) : null,
    v.personal ? el("span", { class: "vw-badge", text: "personal", title: "SciLog's page keeps layout changes in a view called <user>_personal. The name need not say whose (see owner), and it is not private." }) : null,
    sameName.length ? el("span", { class: "vw-badge warn", text: `name used ${sameName.length + 1}×` }) : null);

  const show = el("button", isCurrent ? { class: "vw-show", disabled: "", title: "This view is shown now" }
    : { class: "vw-show", title: "Show the posts of this view (its tags) in the flow; remembered in SciLog for the next time", onclick: () => chooseView(`sv:${v.id}`) },
  isCurrent ? "✓ Shown" : "Show this view");
  const card = el("section", { class: `vw-card${sameName.length ? " vw-dup" : ""}${isCurrent ? " vw-current" : ""}`, id: `vw-${v.id}` },
    el("div", { class: "vw-head" }, nameInput, badges, el("span", { class: "spacer" }), show),
    ...accessRows(v, data, reload));

  for (const other of sameName) {
    const diff = viewDifferences(v, other, names);
    card.append(el("div", { class: "vw-diff" },
      el("strong", { text: `Compared with the other "${other.name}" (made ${made(other)}): ` }),
      diff.length ? el("ul", {}, ...diff.map((d) => el("li", { text: d }))) : el("span", { text: "no difference in what they show -- one of them can go." })));
  }

  for (const p of v.panels) {
    const box = el("div", { class: "vw-panel" });
    const title = el("input", { class: "vw-title", value: p.title, placeholder: "(no title)" });
    if (!editable) title.setAttribute("readonly", "");
    title.oninput = () => { panelChange(p.index).title = title.value; dirty(); };
    box.append(el("div", { class: "vw-ptitle" }, el("span", { class: "vw-type", text: p.type || "panel" }), title,
      el("span", { class: "vw-size", text: `${p.size[0]}×${p.size[1]} at ${p.at[0]},${p.at[1]}` })));
    if (p.type === "logbook") {
      const ids = p.logbooks.map((l) => l.id);
      const chips = el("div", { class: "vw-chips" });
      const changed = () => { panelChange(p.index).logbooks = [...ids]; drawChips(); dirty(); };
      const drawChips = () => {
        chips.replaceChildren(el("span", { class: "vw-chip main", text: p.target_name || (p.target === state.logbook.id ? state.logbook.name : "this logbook") }),
          ...ids.map((id) => el("span", { class: `vw-chip${names.has(id) ? "" : " unknown"}`, title: id }, logbookName(names, id),
            editable ? el("button", { title: "Remove from this panel", onclick: () => { ids.splice(ids.indexOf(id), 1); changed(); } }, "×") : null)),
          el("button", { class: "vw-plus", title: "Show another logbook in this panel", onclick: (ev) => {
            if (!editable) { allowThenReload(); return; }
            choose(ev.currentTarget, {
              placeholder: "Logbook name, pgroup or location",
              items: () => state.logbooks.filter((l) => l.id !== p.target && !ids.includes(l.id))
                .map((l) => ({ value: l.id, label: l.name || l.id, meta: [l.pgroup, l.location].filter(Boolean).join(" · ") })),
              pick: (id) => { ids.push(id); if (!names.has(id)) names.set(id, state.logbooks.find((l) => l.id === id)?.name || id); changed(); },
            });
          } }, "＋ Add logbook"));
      };
      drawChips();
      box.append(el("div", { class: "vw-row" }, el("span", { class: "vw-label", text: "Shows:" }), chips));
      if (p.duplicates > 0) box.append(el("div", { class: "vw-hint", text: `${p.duplicates} logbook${p.duplicates > 1 ? "s are" : " is"} listed twice; saving this panel drops the doubles.` }));
    }
    for (const [key, label] of [["tags", "Only tags"], ["excludeTags", "Hide tags"]]) {
      const list = [...p[key]];
      const chips = el("div", { class: "vw-chips" });
      const draw = () => chips.replaceChildren(
        ...(list.length ? [] : [el("span", { class: "vw-none", text: key === "tags" ? "all posts" : "none" })]),
        ...list.map((t) => el("span", { class: "vw-chip tag" }, `# ${t}`,
          editable ? el("button", { title: "Remove", onclick: () => { list.splice(list.indexOf(t), 1); panelChange(p.index)[key] = [...list]; draw(); dirty(); } }, "×") : null)),
        el("button", { class: "vw-plus", title: key === "tags" ? "Show only posts with this tag" : "Hide posts with this tag", onclick: (ev) => {
          if (!editable) { allowThenReload(); return; }
          choose(ev.currentTarget, {
            placeholder: "Tag (pick or type a new one)", free: true,
            items: () => knownTags().filter(([t]) => !list.includes(t)).map(([t, n]) => ({ value: t, label: `# ${t}`, meta: n ? `${n} post${n > 1 ? "s" : ""} here` : "used in a view" })),
            pick: (t) => { if (!list.includes(t)) { list.push(t); panelChange(p.index)[key] = [...list]; draw(); dirty(); } },
          });
        } }, "＋ Tag"));
      draw();
      box.append(el("div", { class: "vw-row" }, el("span", { class: "vw-label", text: `${label}:` }), chips));
    }
    card.append(box);
  }

  if (editable) {
    save.onclick = async () => {
      save.disabled = true;
      const body = { logbook: state.logbook.id, version: v.version,
                     changes: Object.assign({}, "name" in changes ? { name: changes.name } : {}, changes.panels.size ? { panels: [...changes.panels.values()] } : {}) };
      try { await writeApi(`/api/view/${v.id}`, "POST", body); toast(`View "${body.changes.name || v.name}" saved in SciLog`); reload(); }
      catch (e) { toast(`Not saved: ${e.message}`); save.disabled = false; }
    };
    const del = el("button", { class: "vw-delete", onclick: async () => {
      if (!confirm(`Delete the view "${v.name}" (made ${made(v)}) from SciLog?\n\nIt disappears for everyone who uses this logbook. ` +
                   "A copy is kept on this computer (scilog_view_backups next to the viewer's cache).")) return;
      try { await writeApi(`/api/view/${v.id}/delete`, "POST", { logbook: state.logbook.id, version: v.version }); toast(`View "${v.name}" deleted`); reload(); }
      catch (e) { toast(`Not deleted: ${e.message}`); }
    } }, "Delete …");
    const first = (viewsState.data?.views || [])[0];
    card.append(el("div", { class: "vw-actions" }, del,
      el("button", { title: "A new view with these panels and layout, under another name", onclick: () => copyView(v) }, "⧉ Copy as new view"),
      !opensFirst && v.on === "logbook" && first?.on === "logbook"
        ? el("button", { class: "vw-first", title: "SciLog's page opens a logbook's oldest view: this one takes its place", onclick: () => makeFirst(v, first) }, "⤒ Make SciLog open this first")
        : null,
      el("span", { class: "spacer" }), save));
  }
  return card;
}

// tags in use: this logbook's posts (with counts), then the ones SciLog's views already filter by
function knownTags() {
  const counts = new Map();
  for (const p of state.all) for (const t of p.tags) counts.set(t, (counts.get(t) || 0) + 1);
  for (const v of viewsState.views) for (const pa of v.panels) for (const t of [...pa.tags, ...pa.excludeTags]) if (!counts.has(t)) counts.set(t, 0);
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

async function allowThenReload() {
  if (writeBlocker() !== "off-here") { toast(writeBlocker() ? `Not possible: ${writeBlocker()}` : "Reload the list"); return; }
  await askToAllowWriting();
  if (!writeBlocker()) viewsState.reload?.();
}

// a small list to pick from, filtered as you type, under the button that opened it
function choose(anchor, { items, pick, placeholder, free = false }) {
  document.querySelector(".vw-choose")?.remove();
  const input = el("input", { placeholder, autocomplete: "off" });
  const list = el("ol");
  const box = el("div", { class: "vw-choose" }, input, list);
  let shown = [], active = 0;
  const done = () => { box.remove(); document.removeEventListener("pointerdown", outside, true); };
  const take = (value) => { if (value) pick(value); done(); };
  const fill = () => {
    const f = input.value.trim().toLowerCase();
    shown = items().filter((it) => !f || `${it.label} ${it.meta || ""}`.toLowerCase().includes(f)).slice(0, 200);
    if (free && f && !shown.some((it) => it.value.toLowerCase() === f)) shown.unshift({ value: input.value.trim(), label: `# ${input.value.trim()}`, meta: "new tag" });
    active = 0;
    list.replaceChildren(...shown.map((it, i) => el("li", { class: i === 0 ? "active" : "", onclick: () => take(it.value) },
      el("div", { text: it.label }), it.meta ? el("div", { class: "meta", text: it.meta }) : null)));
    if (!shown.length) list.append(el("li", { class: "meta", text: "Nothing matches." }));
  };
  input.oninput = fill;
  input.onkeydown = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      list.children[active]?.classList.remove("active");
      active = Math.max(0, Math.min(shown.length - 1, active + (e.key === "ArrowDown" ? 1 : -1)));
      list.children[active]?.classList.add("active");
      list.children[active]?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") { e.preventDefault(); take(shown[active]?.value); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(); }
  };
  const outside = (e) => { if (!box.contains(e.target) && e.target !== anchor) done(); };
  document.addEventListener("pointerdown", outside, true);
  anchor.closest("dialog").append(box);
  const a = anchor.getBoundingClientRect(), d = anchor.closest("dialog").getBoundingClientRect();
  box.style.left = `${Math.min(a.left - d.left, d.width - 380)}px`;
  box.style.top = `${a.bottom - d.top + 4}px`;
  fill();
  input.focus();
}
