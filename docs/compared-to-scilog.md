# The SciLog viewer, next to SciLog itself

*What this viewer does differently, and how it is built underneath.*

The viewer is not a replacement for SciLog and does not try to be one. It is a **second client for
the same logbooks**: it calls SciLog's own API (`/api/v1`, LoopBack) with your own bearer token,
writes posts through the same editor SciLog uses (CKEditor 5, same version), and obeys SciLog's own
permissions and edit periods. Everything it shows comes from SciLog and everything written goes
back there, where SciLog's own page shows it as usual.

It grew out of one situation: reading and writing a beamtime logbook of a few thousand posts, on a
console in the hutch, on a laptop in the control room, and on a phone while something is running.
Nothing below is a criticism of SciLog, whose job is the wider one.

---

## 1. How it is built

- **A local server plus a page, with no build step.** A Python server (tornado, ~1400 lines) serves
  a page of plain ES2020 — about 185 kB of JavaScript, no framework, no bundler, no npm. The files
  on disk are the files the browser gets, so a change is a reload.
- **The server is the SciLog client, not the browser.** All SciLog calls are made in Python
  (`requests`, `Authorization: Bearer …`); the page only ever talks to `127.0.0.1`. Two useful
  consequences: the browser's cross-origin rules never enter into it, and the token never reaches
  the page.
- **Three dependencies**: `tornado`, `requests`, `nh3`. That is what makes a one-file build
  (PyInstaller) and an Android app realistic.
- **A store in the server.** Posts are held per logbook and refreshed incrementally — SciLog is
  asked only for snippets changed after the newest `updatedAt` already held — with a disk cache for
  images and attachments keyed by `fileId`, so a figure is fetched from SciLog once per machine.
- **Post HTML is cleaned server-side** with `nh3` (Rust *ammonia*) against an allow-list, and
  rewritten on the way out: CKEditor's `img title=<fileHash>` becomes `/img/<fileId>` at the stored
  width, attachments become `/file/<fileId>`. Interactive HTML plots are served from the same
  server under `Content-Security-Policy: sandbox allow-scripts`, so they run in an origin of their
  own with no access to the page or the token.
- **Local does not mean unguarded.** The server binds loopback only, rejects requests whose `Host`
  is not `localhost`/`127.0.0.1` (DNS rebinding), checks a key of its own, and requires a custom
  header plus a same-origin check on every write.

## 2. Reading a long logbook

- **It is read from its end, in pieces.** The newest ~50 posts first, then older pieces of growing
  size, paged by `createdAt` with `before=`. Posts sharing one instant are handled explicitly: if a
  piece brings nothing new, the next request asks for more rather than stepping past that instant
  and losing them. The last day is therefore on screen in about a second, whatever the size of the
  logbook.
- **The scroll position is anchored from the bottom** while older days are inserted above, so
  reading is never pushed around by what arrives.
- **Rendering is kept cheap**: `content-visibility: auto` on posts, one `IntersectionObserver`
  reused across redraws, and each post's headings parsed once and cached by `(id, updatedAt)`.
- **A sticky day header** that also names the part of the day on screen (night, morning, noon,
  afternoon, evening, late), derived from each post's own timestamp.
- **A scroll rail** down the right: a touch-sized handle, a tick per day, and — while held — the
  day, the part of day and the nearest heading above that point. Its index of positions is computed
  once per change, so dragging through thousands of posts costs nothing per step.

## 3. Finding things

- **One pane, three views, only the visible one drawn**: the **outline** (every heading of every
  post), the **stream** (months, days, posts) and the **map** (the flow in miniature, where
  figures, tables, lists and code are recognisable by shape). They grow with the logbook exactly as
  the flow does — older material inserted above, scroll preserved.
- **Fuzzy search in a Web Worker** (`search-worker.js`), so typing, scrolling and the phone's Back
  button stay responsive while a large logbook is searched. Words are folded (accents, case) and
  cached per post; results come back scored, with previews.
- **Views side by side**: the viewer's own (all, mine, by tag) next to **SciLog's own views**,
  which are listed, told apart when they share a name, and can be renamed, changed or deleted — a
  local copy is written first.
- **Tasks** in a pane, draggable into order; that order is stored back in SciLog, so everyone sees
  it.

## 4. Writing

- **CKEditor 5, the same version as SciLog**, so a post written here is byte-for-byte the same kind
  of HTML. Images upload to SciLog as they are pasted or dropped; drafts stay in the browser until
  saved.
- **Markdown shortcuts as in SciLog**: `#` heading, `##` subheading — the heading models are named
  as CKEditor names them, which is what the autoformat derives the hash count from.
- **Writing is off until switched on per logbook**, and SciLog's edit period and ownership rules
  are passed through rather than worked around.
- Comments, replies and post details behave as in SciLog.

## 5. When something is away

- **Logbooks kept on this computer**: chosen logbooks are read to their first post and written into
  the viewer's cache — posts, tasks, and the figures and attachments in the same file cache the
  pages are served from. When SciLog cannot be reached (no network, a token that has run out) those
  copies are read instead, marked as copies, read-only. A failure that is *not* a missing SciLog —
  a logbook you may not see — stays an error, deliberately.
- **The viewer's own program closed**: the page notices, says so, polls `/api/alive`, and continues
  by itself when it returns. Its key is kept between starts, so a tab left open is let back in; a
  second start hands the browser to the viewer already running instead of taking another port.

## 6. The same thing elsewhere

- **Android**: the identical Python server runs inside the app (Chaquopy) with the page in a
  WebView, and SciLog's own login (PSI account, MFA) happens in-app so no token is copied by hand.
- **One-file programs** for Linux, Windows and macOS, plus `.deb`, `.rpm` and a Windows installer
  with a desktop entry.
- **A browser-only build** (`scilog_viewer/web/`) where a single script replaces the server in the
  page. It is finished and tested, and today it can only read copies kept in the browser: SciLog's
  API answers a cross-origin call for `https://scilog.psi.ch` alone, so a viewer served from any
  other origin is refused before it starts. One allow-listed origin, or the static build served
  from SciLog itself, would open it.
- **A generated logbook** (`--demo`, 1729 posts with drawn figures) for trying it, for tests and
  for demonstrations with no account and no network.

---

## In short

SciLog keeps the data, the accounts and the authority. This is one more window onto it, built small
and dependency-light so that it can run on a console, in a phone app or as a single file, and
shaped for reading a beamtime quickly. Any of it is welcome to be taken into SciLog itself, and we
would be glad to help.
