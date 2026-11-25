"""Logbooks kept on this computer, to read when SciLog cannot be reached.

The browser-only viewer keeps its copies in the browser, because that is all it has. Here
the viewer has a computer under it, so a copy is files in the cache the viewer already
keeps: the posts of a logbook exactly as SciLog gave them, its tasks, and -- unless only
the text is wanted -- every image and attachment, in the same file cache the pages are
served from. So a kept logbook needs nothing further downloaded to be read.

A copy is read when SciLog cannot be: no network, no token, or a token that has run out.
Nothing is kept until it is asked for, and unchecking a logbook removes it, with the files
that no other copy still wants.

    store.offline.keep("66d...", with_files=True)   # read it all and write it here
    store.offline.rows()                            # what is kept, how much, since when
    store.offline.drop("66d...")                    # and gone again
"""

import datetime
import json
import os
import shutil
import threading
from pathlib import Path

from scilog_viewer import client as logs_scilog


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def unreachable(exc):
    """Is this the kind of failure a kept copy answers for?

    Not every failure: a logbook that SciLog refuses to show, or a post that is not there,
    must stay a plain error. These are the ones that mean "SciLog is not available to this
    viewer right now" -- no network, a name that does not resolve, a timeout, a token that
    is gone or has run out.
    """
    import requests.exceptions as re

    if isinstance(exc, (logs_scilog.TokenError, re.ConnectionError, re.Timeout, OSError)):
        return True
    if isinstance(exc, re.HTTPError):
        code = getattr(getattr(exc, "response", None), "status_code", None)
        return code in (401, 403, 502, 503, 504)
    return False


class Copies:
    """The logbooks kept here, and the one copy being made at the moment."""

    def __init__(self, store, where=None):
        self.store = store
        self.where = Path(where or logs_scilog.cache_dir() / "offline")
        self._lock = threading.Lock()
        #: what a copy being made is doing, for the page to follow; None when nothing is
        self.job = None

    # -- what is kept ---------------------------------------------------------------------

    def _path(self, logbook_id):
        return self.where / f"{logbook_id}.json"

    def _read(self, logbook_id):
        try:
            return json.loads(self._path(logbook_id).read_text())
        except (OSError, ValueError):
            return None

    def kept(self):
        """{logbook id: the copy}, as they were written."""
        out = {}
        for path in sorted(self.where.glob("*.json")):
            data = self._read(path.stem)
            if data is not None:
                out[path.stem] = data
        return out

    def has(self, logbook_id):
        return self._path(logbook_id).exists()

    def rows(self):
        """One line per copy for the page: what it is and how much of it."""
        return [{"id": i, "name": (d.get("logbook") or {}).get("name") or i,
                 "posts": len(d.get("raw") or []), "files": len(d.get("files") or []),
                 "bytes": d.get("bytes") or 0, "when": d.get("when"),
                 "with_files": bool(d.get("with_files", True))}
                for i, d in self.kept().items()]

    def logbooks(self):
        """The kept logbooks as the picker lists them, marked as copies."""
        rows = []
        for i, d in self.kept().items():
            book = dict(d.get("logbook") or {"id": i, "name": i})
            book["offline"] = True
            book["offline_when"] = d.get("when")
            rows.append(book)
        return sorted(rows, key=lambda b: (b.get("name") or "").lower())

    def free(self):
        """Room left where the copies go, in bytes (0 if it cannot be told)."""
        try:
            self.where.mkdir(mode=0o700, parents=True, exist_ok=True)
            return shutil.disk_usage(self.where).free
        except OSError:
            return 0

    # -- making one -----------------------------------------------------------------------

    def keep(self, logbook_id, with_files=True, note=None):
        """Read the whole logbook and write it here; `note(doing, done, of)` follows along.

        It is read through the store as the page reads it, so the posts land in the store's
        own memory too and the files in its file cache -- which is what makes the copy: the
        page asks for `/img/<id>` exactly as before and the cache answers, network or not.
        """
        say = note or (lambda *a: None)
        say("looking the logbook up", 0, 0)
        book = next((b for b in self.store.list_logbooks() if b["id"] == logbook_id), None)
        say("reading the posts", 0, 0)
        self.store.posts(logbook_id)                       # the whole logbook, not a piece
        raw = list(self.store.logbooks[logbook_id]["raw"].values())

        files, size = [], 0
        if with_files:
            wanted, seen = [], set()
            for record in raw:
                for f in (record.get("files") or ()):
                    if f.get("fileId") and f["fileId"] not in seen:
                        seen.add(f["fileId"])
                        wanted.append(f["fileId"])
            for n, file_id in enumerate(wanted, 1):
                say("keeping the figures and attachments", n, len(wanted))
                try:
                    data, _type, _name = self.store.file(file_id)
                except Exception:
                    continue           # one that cannot be read does not stop the others
                files.append(file_id)
                size += len(data)

        tasks = []
        try:
            tasks = self.store.tasks(logbook_id)
        except Exception:
            pass                        # a logbook without tasks, or none to be read

        say("writing it down", 0, 0)
        data = {"logbook": book, "raw": raw, "tasks": tasks, "files": files,
                "bytes": size, "with_files": bool(with_files), "when": _now()}
        text = json.dumps(data).encode()
        self.where.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self._path(logbook_id).with_suffix(".part")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(text)
        tmp.replace(self._path(logbook_id))                # never half a copy
        data["bytes"] = size + len(text)
        return {"id": logbook_id, "name": (book or {}).get("name") or logbook_id,
                "posts": len(raw), "files": len(files), "bytes": data["bytes"],
                "when": data["when"], "with_files": bool(with_files)}

    def drop(self, logbook_id):
        """Remove a copy, and the files no other copy still wants."""
        mine = set((self._read(logbook_id) or {}).get("files") or ())
        self._path(logbook_id).unlink(missing_ok=True)
        others = set()
        for data in self.kept().values():
            others.update(data.get("files") or ())
        for file_id in mine - others:
            try:
                (self.store.cache_dir / file_id).unlink(missing_ok=True)
                (self.store.cache_dir / file_id).with_suffix(".json").unlink(missing_ok=True)
            except OSError:
                pass

    # -- reading one ----------------------------------------------------------------------

    def load(self, logbook_id):
        """Put a copy into the store as though it had just been read from SciLog.

        `since` stays empty on purpose: the store then asks SciLog for nothing further,
        which is the whole point here, and the logbook is marked whole so the page stops
        asking for older pieces.
        """
        data = self._read(logbook_id)
        if data is None:
            return False
        raw = data.get("raw") or []
        book = {"posts": {}, "raw": {}, "since": "", "from": "", "whole": True}
        made = []
        for record in raw:
            book["raw"][record["id"]] = record
            book["posts"][record["id"]] = self.store.record(record)
            if record.get("createdAt"):
                made.append(record["createdAt"])
        book["from"] = min(made) if made else ""
        with self.store._lock:
            self.store.logbooks[logbook_id] = book
        self.store._link_quotes(book, raw)
        for record in raw:
            book["posts"][record["id"]] = self.store.record(record)
        if data.get("tasks"):
            self.store._tasks[logbook_id] = {t["id"]: t for t in data["tasks"] if t.get("id")}
        return True
