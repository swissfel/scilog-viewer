// SciLog viewer: the logbooks kept on this computer (offline.py).
//
// A button in the bar ("📴 Offline") opens a list of the logbooks this token reads, each with
// a checkbox: the checked ones are read down to their first post and written into the viewer's
// cache, with their figures and attachments, so they can be read when SciLog cannot be -- no
// network, no token, or one that has run out. Unchecking one removes it again.
//
// The copying runs in the viewer, not in this page, so closing the page does not stop it: the
// panel only follows along, asking /api/offline while it goes.
"use strict";

(() => {
  if (window.ScilogBrowser) return;    // the browser-only viewer has its own, keeping copies in the browser

  const mb = (n) => (n >= 1 << 30 ? `${(n / (1 << 30)).toFixed(1)} GB` : `${Math.max(1, Math.round(n / (1 << 20)))} MB`);
  const when = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");

  const button = el("button", { id: "offline-button", title: "Logbooks kept on this computer, to read when SciLog cannot be reached" },
    "📴", el("span", { class: "lbl" }, " Offline"));
  button.addEventListener("click", () => openOffline());
  const badge = $("#token-badge");
  badge.parentNode.insertBefore(button, badge);

  let follow = null;

  async function openOffline() {
    $("#offline-dialog")?.remove();
    const body = el("div", { class: "of-body" }, el("p", { class: "of-muted" }, el("span", { class: "spinner", "aria-hidden": "true" }), " Reading …"));
    const status = el("div", { class: "of-status", role: "status" });
    const save = el("button", { class: "primary", disabled: "" }, "Keep the checked ones");
    const dialog = el("dialog", { id: "offline-dialog", "aria-label": "Logbooks kept on this computer" },
      el("div", { class: "ed-head" }, el("strong", { text: "Kept on this computer" }), el("span", { class: "spacer" }),
        el("button", { title: "Close", onclick: () => dialog.close() }, "✕")),
      body,
      el("div", { class: "of-foot" }, status, el("button", { onclick: () => dialog.close() }, "Close"), save));
    dialog.addEventListener("close", () => { clearInterval(follow); follow = null; dialog.remove(); });
    document.body.append(dialog);
    dialog.showModal();
    try {
      await fill(body, status, save, dialog);
    } catch (e) {
      body.replaceChildren(el("p", { class: "of-bad", text: `The copies could not be read: ${e.message}` }));
    }
  }

  async function fill(body, status, save, dialog) {
    const st = await api("/api/offline");
    const kept = new Map(st.rows.map((r) => [r.id, r]));
    // Offline, SciLog lists nothing: then the copies themselves are the list, so that what is
    // kept can still be seen (and removed) without a network.
    const books = st.reachable ? st.books : st.rows.map((r) => ({ id: r.id, name: r.name }));
    const withFiles = el("input", { type: "checkbox", checked: "" });
    const boxes = new Map();

    const list = el("ul", {}, ...books.map((b) => {
      const row = kept.get(b.id);
      const box = el("input", { type: "checkbox", value: b.id });
      if (row) box.checked = true;
      boxes.set(b.id, box);
      return el("li", {}, el("label", {}, box, el("span", { class: "of-name", text: b.name || b.id }),
        el("span", { class: `of-kept${row ? " yes" : ""}` },
          row ? `${row.posts} posts · ${mb(row.bytes)}${row.with_files ? "" : " · text only"} · ${when(row.when)}` : "")));
    }));

    body.replaceChildren(
      el("p", {}, "Checked logbooks are kept in ", el("code", { text: st.where }), ", with their figures and attachments, "
        + "and are read when SciLog cannot be reached. Everything stays on this computer."),
      st.reachable ? null : el("p", { class: "of-bad", text: `SciLog cannot be reached now${st.why ? `: ${st.why}` : ""}. The copies below are what can be read.` }),
      books.length ? list : el("p", { class: "of-muted", text: "No logbook to keep: SciLog lists none and nothing is kept here yet." }),
      el("label", { class: "of-tools" }, withFiles, " Keep the figures and attachments too (without them a copy is small, but shows no pictures)"),
      el("p", { class: "of-muted", text: `${mb(st.free)} free where they go.` }));
    save.disabled = !books.length;

    save.onclick = async () => {
      const keep = [...boxes.entries()].filter(([, b]) => b.checked).map(([id]) => id);
      save.disabled = true;
      status.textContent = "Starting …";
      try {
        await writeApi("/api/offline/keep", "POST", { keep, files: withFiles.checked });
      } catch (e) {
        status.textContent = e.message;
        save.disabled = false;
        return;
      }
      clearInterval(follow);
      follow = setInterval(() => step(body, status, save, dialog), 1000);
      step(body, status, save, dialog);
    };
  }

  async function step(body, status, save, dialog) {
    let st;
    try {
      st = await api("/api/offline");
    } catch (e) {
      return;                                  // the viewer is busy copying: ask again in a second
    }
    const job = st.job;
    if (!job || job.ended) {
      clearInterval(follow);
      follow = null;
      status.textContent = job && job.error ? job.error : "Kept.";
      status.classList.toggle("of-bad", !!(job && job.error));
      save.disabled = false;
      await fill(body, status, save, dialog);  // the sizes and dates as they are now
      return;
    }
    const name = (st.rows.find((r) => r.id === job.logbook) || {}).name || "the logbook";
    const how = job.of ? ` ${job.done} of ${job.of}` : "";
    status.textContent = `${name}: ${job.doing}${how}${job.left > 1 ? ` (${job.left - 1} more to go)` : ""} …`;
  }
})();
