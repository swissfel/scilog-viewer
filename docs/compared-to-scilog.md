# The SciLog viewer, next to SciLog itself

*A short tour of what this viewer does differently, and why.*

The viewer is not a replacement for SciLog and does not try to be one. It is a second way to
**read and write the very same logbooks**: it calls SciLog's own API with your own token, writes
through SciLog's own editor, and obeys SciLog's own permissions and edit periods. Everything it
shows comes from SciLog, and everything you write goes back into SciLog, where SciLog's page shows
it as usual.

It exists because reading during a beamtime asks for something slightly different from what a
dashboard is built for: hundreds of posts in a night, read on a screen in the hutch, on a laptop in
the control room, or on a phone while something else is running. Everything below grew out of that,
and none of it is a criticism of SciLog, whose job is wider than this one.

---

## 1. Fundamentals — what is actually different underneath

- **One logbook as a continuous flow of days.** Instead of a dashboard of widgets and pages, a
  logbook is one scrollable stream, newest at the bottom, with new posts appearing by themselves as
  they are written. Reading a shift means scrolling, not paging.
- **A long logbook opens at its end.** The newest posts are on the screen immediately; older days
  fill in above while you read, each piece larger than the last. A logbook of a few thousand posts
  is usable within a second rather than after it has all arrived.
- **Everything runs on your own machine.** A small local server (Python) serves the page to
  `127.0.0.1` and talks to SciLog with your token. No third party is involved, nothing is stored
  outside your computer, and the page never reaches SciLog from the browser.
- **Your account, your rights.** The viewer has no accounts, no roles and no rules of its own: what
  you may read and change is exactly what SciLog grants your token.
- **Read-only until you say otherwise.** Writing is switched off per logbook and must be turned on
  deliberately. A misplaced click cannot change a logbook that has not been opened for writing.
- **Logbooks can be kept for offline reading.** Chosen logbooks are copied onto your own computer —
  posts, tasks, figures and attachments — and are read when SciLog cannot be reached: no network, or
  a token that has run out. Read-only, naturally, since writing needs SciLog.
- **It runs where you are.** The same viewer is a program for Linux, Windows and macOS (with
  installers and a desktop icon), an Android app with its own SciLog login, and a Python package.

## 2. Reading and finding things — the day-to-day

- **A day header that stays put**, telling you which day you are in and which part of it you are
  reading: night, morning, noon, afternoon, evening, late. On a long night shift this answers
  "when was this?" without a single click.
- **A scroll rail down the right side**, with a handle wide enough for a thumb and a mark for every
  day. While you hold it, it says where it would take you — the day, the part of that day, and the
  heading above that place — so you can aim rather than guess.
- **Three ways to see the shape of a logbook**, in one pane on the left:
  - the **outline**: every heading of every post, as one table of contents;
  - the **stream**: months, days and posts, foldable;
  - the **map**: the whole flow drawn in miniature, where figures, tables, lists and code are
    recognisable by their shape alone. A click anywhere jumps there.
- **Search that forgives typing.** Fuzzy search with previews, which matters when you half-remember
  a sample name at four in the morning.
- **Figures you can actually read on a phone.** Images open on their own, pinch- or wheel-zoomable,
  draggable, dismissed with a double tap. Interactive HTML plots run inline, sandboxed.
- **Views side by side.** The viewer's own views of the flow (all, mine, by tag) sit next to
  **SciLog's own views**, which are listed, told apart when they share a name, and can be renamed,
  changed or removed — with a local copy kept first, just in case.
- **Tasks in a pane**, which can be dragged into the order that suits the experiment; that order is
  stored in SciLog, so it is there for everyone.
- **A link to a single post**, alone or in its context, for pasting into a message or a report.
- **A quick flick upwards offers the way back to the top**, and withdraws by itself if unused.

## 3. Writing — deliberately close to SciLog

- **SciLog's own editor** (CKEditor 5, the same version), so a post written here looks exactly like a
  post written there, and nothing needs converting.
- **Images are uploaded as they are pasted or dropped**, into SciLog, at once.
- **Drafts are kept in the browser** until saved, so a closed laptop does not lose a half-written post.
- **Comments, replies and a post's details** work as they do in SciLog.
- **Markdown shortcuts as in SciLog**: `#` for a heading, `##` for a subheading.
- **SciLog's edit rules are respected**, including the edit period and whose posts you may change.

## 4. When something is away

- **SciLog unreachable**: the kept copies are read instead, and the viewer says plainly that this is
  what you are looking at.
- **The viewer's own program closed** (usually with the terminal it ran in): the page notices, says
  so, waits for it, and carries on by itself once it is back — an open editor and its draft are left
  untouched. Starting the viewer again simply reopens the one that is running.

## 5. Smaller comforts

- **Keyboard throughout**: panes, search, tasks and the outline all have a key.
- **Dark and light** follow the system.
- **Narrow screens** are a first-class case, not an afterthought: panes fold, the rail widens for
  touch, and labels shorten rather than wrap.
- **A made-up logbook** (`--demo`) of 1729 posts with generated figures, for trying the viewer, for
  tests and for demonstrations, with no SciLog account and no network at all.

---

## In short

SciLog keeps the data, the accounts and the authority; the viewer is one more window onto it, shaped
for reading a beamtime quickly and for the places where a browser tab and a network are not a given.
Every improvement above is welcome to be taken into SciLog itself, and we would be glad to help with
that.
