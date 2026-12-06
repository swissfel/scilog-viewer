"""scilog_viewer.server -- the local server: SciLog's posts, files and views
seen through your own token, and the page in scilog_viewer/static.

It binds 127.0.0.1 and checks a random token (cookie after the first visit);
writes need a header only the page itself sends and the page's own origin.
"""

import asyncio
import datetime
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tornado.web
from tornado.ioloop import IOLoop

from scilog_viewer import client as logs_scilog
from scilog_viewer import content

logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "scilog_viewer_token"
DEFAULT_PORT = 8798
SCILOG_WEB = "https://scilog.psi.ch"
#: a time as SciLog writes it (ISO 8601), as far as a where clause needs to trust it
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ][\d:.]{5,15}(Z|[+-]\d{2}:?\d{2})?$")
_ID = re.compile(r"^[0-9a-f]{24}$")
#: which logbooks may be written to: ~/.config/scilog-viewer/config.json {"write_logbooks": [ids] or "all"}
CONFIG_PATH = logs_scilog.CONFIG_DIR / "config.json"
#: until a user says otherwise, no logbook is written to
DEFAULT_WRITE_LOGBOOKS = []
MAX_UPLOAD = 50 * 1024 * 1024


def load_config(path=None):
    try:
        cfg = json.loads(Path(path or CONFIG_PATH).read_text())
    except (OSError, ValueError):
        cfg = {}
    cfg.setdefault("write_logbooks", DEFAULT_WRITE_LOGBOOKS)
    return cfg


def save_config(cfg, path=None):
    """Write the config (only this user may read it)."""
    path = Path(path or CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)


def view_version(raw):
    """A fingerprint of what a view says: legacy views carry no updatedAt."""
    keep = {k: raw.get(k) for k in ("name", "description", "configuration", "parentId", "location")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def scilog_order(rows, logbook_id):
    """Views in the order SciLog's page lists them: the logbook's own first, then its
    location's, each oldest first (SciLog asks without an order, and gets them as stored).
    The first is the one SciLog's page opens."""
    return sorted(rows, key=lambda r: (r.get("parentId") != logbook_id, r["id"]))


def _readers(lb):
    """Who can read a logbook: its readACL, or (older ones) its owner and access groups."""
    if isinstance(lb.get("readACL"), list) and lb["readACL"]:
        return sorted(set(lb["readACL"]))
    return sorted({g for g in [lb.get("ownerGroup"), *(lb.get("accessGroups") or ())] if g})


def _editors(lb):
    if isinstance(lb.get("updateACL"), list) and lb["updateACL"]:
        return sorted(set(lb["updateACL"]))
    return _readers(lb)


def default_view_configuration(logbook_id):
    """SciLog's own default layout (web/src/app/core/views.service.ts): tasks beside the logbook."""
    return {"isTemplate": False, "widgetConfig": [
        {"cols": 1, "rows": 4, "y": 0, "x": 0, "config": {"general": {"type": "tasks", "title": "Tasks"}, "filter": {}, "view": {}}},
        {"cols": 2, "rows": 4, "y": 0, "x": 1, "config": {"general": {"type": "logbook", "title": "Logbook view"},
         "filter": {"targetId": logbook_id, "additionalLogbooks": [], "tags": []},
         "view": {"order": ["defaultOrder ASC"], "hideMetadata": False, "showSnippetHeader": False}}}]}


def view_summary(raw, logbook_id, names):
    """A view as the page shows it: name, when made (from its id), panels in words."""
    panels = []
    for i, w in enumerate((raw.get("configuration") or {}).get("widgetConfig") or []):
        cfg = w.get("config") or {}
        general, filt = cfg.get("general") or {}, cfg.get("filter") or {}
        others = []
        for lid in filt.get("additionalLogbooks") or []:
            if lid not in [o["id"] for o in others]:
                others.append({"id": lid, "name": names.get(lid, ""), "readable": lid in names})
        panels.append({"index": i, "type": general.get("type") or "", "title": general.get("title") or "",
                       "target": filt.get("targetId") or "", "target_name": names.get(filt.get("targetId"), ""),
                       "tags": list(filt.get("tags") or []), "excludeTags": list(filt.get("excludeTags") or []),
                       "snippetType": list(filt.get("snippetType") or []), "logbooks": others,
                       "duplicates": len(filt.get("additionalLogbooks") or []) - len(others),
                       "size": [w.get("cols"), w.get("rows")], "at": [w.get("x"), w.get("y")]})
    name = raw.get("name") or ""
    return {"id": raw["id"], "name": name, "description": raw.get("description") or "", "owner": raw.get("ownerGroup") or "",
            "created": int(raw["id"][:8], 16) if _ID.match(raw.get("id", "")) else 0,
            "on": "logbook" if raw.get("parentId") == logbook_id else "location",
            "personal": name.endswith("_personal"), "template": bool((raw.get("configuration") or {}).get("isTemplate")),
            # who may read it, as SciLog says (None: SciLog did not say -- newer views come without it)
            "read": [str(g) for g in raw["readACL"]] if isinstance(raw.get("readACL"), list) else None,
            "edit": [str(g) for g in raw["updateACL"]] if isinstance(raw.get("updateACL"), list) else None,
            "panels": panels, "version": view_version(raw)}


def _tag_list(value):
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
        raise ValueError("tags must be a list of words")
    return [t.strip() for t in value if t.strip()]


def apply_view_changes(raw, changes):
    """The PATCH payload for a view: name/description, and per panel
    {"index", "title", "tags", "excludeTags", "logbooks": [ids]}. Everything
    else of the view (layout, order, widget kinds) is kept as it is."""
    config = json.loads(json.dumps(raw.get("configuration") or {}))
    widgets = config.get("widgetConfig") or []
    payload = {}
    if "name" in changes:
        name = str(changes["name"]).strip()
        if not name:
            raise ValueError("a view needs a name")
        payload["name"] = name[:120]
    if "description" in changes:
        payload["description"] = str(changes["description"])[:500]
    for ch in changes.get("panels") or []:
        i = ch.get("index")
        if not isinstance(i, int) or not 0 <= i < len(widgets):
            raise ValueError("no such panel")
        cfg = widgets[i].setdefault("config", {})
        if "title" in ch:
            cfg.setdefault("general", {})["title"] = str(ch["title"])[:120]
        filt = cfg.setdefault("filter", {})
        for key in ("tags", "excludeTags"):
            if key in ch:
                filt[key] = _tag_list(ch[key])
        if "logbooks" in ch:
            ids = ch["logbooks"]
            if not isinstance(ids, list) or not all(isinstance(x, str) and _ID.match(x) for x in ids):
                raise ValueError("logbooks must be logbook ids")
            filt["additionalLogbooks"] = list(dict.fromkeys(ids))
    if changes.get("panels"):
        payload["configuration"] = config
    if not payload:
        raise ValueError("nothing to change")
    return payload


#: SciLog's role of every logged-in user: in a readACL, readable by everyone with a PSI account
EVERYONE_LOGGED_IN = "any-authenticated-user"


def _epoch(iso):
    try:
        return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def _first_line(text):
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:120]
    return ""


def _in_order(post):
    """Posts as the page shows them: oldest first, and by id where the instant is the same."""
    return (post["t"], post["id"])


class Store:
    """Posts of the logbooks looked at, kept up to date incrementally (posts
    created or edited since the last look), and a file cache."""

    def __init__(self, reader=None, cache_dir=None, config=None):
        self._reader = reader
        self.logbooks = {}  # id -> {"posts": {id: record}, "raw": {id: post as SciLog has it}, "since": iso}
        self._locks = {}
        self._tasks = {}  # logbook id -> {task id: task as SciLog has it}, as last read
        self._lock = threading.Lock()
        self.cache_dir = Path(cache_dir or logs_scilog.cache_dir() / "scilog_files")
        self.config = config if config is not None else load_config()
        #: where set_write_logbook() saves (none for a store given its config, e.g. in tests)
        self.config_path = CONFIG_PATH if config is None else None
        self.uploads = {}  # fileId -> file container, uploaded while editing
        self._me = None
        # whose SciLog access: "beamline" (the functional account), "stored" (the personal token kept
        # in ~/.eco/scilog_token), "temporary" (a token held in this process only) or "given" (tests);
        # None: not chosen yet -- on a shared account nothing is read until it is
        self.access = "given" if reader is not None else None
        self._temporary = None  # (token, until): never written anywhere
        from scilog_viewer.offline import Copies

        #: logbooks kept on this computer, read when SciLog cannot be (offline.py)
        self.offline = Copies(self)

    #: the longest a temporary token is used (hours), whatever its own expiry says
    TEMPORARY_HOURS = 8

    class NotChosen(logs_scilog.TokenError):
        """On a shared account, whose access to use has not been chosen yet."""

    @property
    def reader(self):
        if self.access == "temporary" and self._temporary and self._temporary[1] < time.time():
            self._forget_access()
            raise logs_scilog.TokenError(f"the temporary token was used for {self.TEMPORARY_HOURS} hours and is forgotten now")
        if self._reader is None:
            access = self.access
            if access is None:
                if logs_scilog._shared_account():
                    raise self.NotChosen("choose whose SciLog access to use")
                access = "stored" if logs_scilog.token()[0] else "beamline"
            if access == "temporary":
                value, until = self._temporary
                r = logs_scilog.Reader(value, timeout=60)
                hhmm = datetime.datetime.fromtimestamp(until).strftime("%H:%M")
                r.identity = f"{logs_scilog.describe(value).split(',')[0]} (temporary, until {hhmm})"
            else:
                r = logs_scilog.reader(timeout=60, personal=access == "stored")
            self._reader, self.access = r, access
        return self._reader

    def _forget_access(self):
        with self._lock:
            self._reader = None
            self._me = None
            self.access = None if self.access != "given" else "given"
            self._temporary = None
            self.logbooks.clear()  # what may be read depends on whose access it is
            self._tasks.clear()

    def access_options(self):
        """What can be chosen here: the beamline account (if its password is readable), the
        stored personal token (not on a shared account), a temporary token (always)."""
        shared = bool(logs_scilog._shared_account())
        stored, _ = (None, None) if shared else logs_scilog.token()
        out = {"shared": shared, "temporary_hours": self.TEMPORARY_HOURS,
               "beamline": {"available": logs_scilog.functional_available(), "who": logs_scilog.FUNCTIONAL_USER},
               "stored": {"available": bool(stored)}}
        if stored:
            exp = logs_scilog.claims(stored).get("exp")
            out["stored"].update(who=logs_scilog.describe(stored).split(",")[0], expires=exp,
                                 available=not (exp and exp < time.time()))
        return out

    def choose_access(self, kind):
        """Read SciLog from now on as the beamline account ("beamline") or with the stored
        personal token ("stored"); returns the new token_status()."""
        opts = self.access_options()
        if kind not in ("beamline", "stored"):
            raise ValueError("choose 'beamline' or 'stored' (a temporary token is entered instead)")
        if not opts[kind]["available"]:
            raise ValueError("the beamline account's password is not readable here" if kind == "beamline"
                             else "there is no valid personal token kept here")
        self._forget_access()
        self.access = kind
        return self.token_status()

    def list_logbooks(self):
        try:
            rows = self.reader.logbooks()
        except Exception as exc:
            # No SciLog right now: the copies kept here are what there is to read. They are
            # marked, so the page can say so rather than look like the whole of SciLog.
            from scilog_viewer import offline as _offline

            kept = self.offline.logbooks() if _offline.unreachable(exc) else []
            if not kept:
                raise
            return kept
        for lb in rows:
            lb["url"] = f"{SCILOG_WEB}/logbooks/{lb['id']}/dashboard"
        return rows

    # -- the token ------------------------------------------------------------------------

    def token_status(self):
        """{"ok", "identity", "personal", "expires" (epoch), "why", "can_set" (a token may be
        kept here), "access", "must_choose", "options"}: whether SciLog can be read, as whom,
        until when, and what else could be chosen."""
        can_set = not logs_scilog._shared_account()
        base = {"can_set": can_set, "options": self.access_options()}
        try:
            r = self.reader
        except self.NotChosen:
            return {**base, "ok": False, "must_choose": True, "why": "Choose whose SciLog access to use"}
        except logs_scilog.TokenError as exc:
            text = str(exc)
            why = (text if "temporary" in text else "SciLog refused the token (expired?)" if "refused" in text
                   else "There is no SciLog token here yet")
            return {**base, "ok": False, "why": why, "must_choose": logs_scilog._shared_account() is not None}
        exp = logs_scilog.claims(r.token).get("exp")
        personal = not r.identity.startswith("the beamline account")
        if self.access == "temporary":
            exp = min(exp or self._temporary[1], self._temporary[1])
        if personal and exp and exp < time.time():
            return {**base, "ok": False, "why": "the SciLog token has expired", "expires": exp}
        return {**base, "ok": True, "identity": r.identity, "personal": personal, "access": self.access,
                "expires": exp if personal else None}

    def set_token(self, value, keep=True):
        """Check a token with SciLog and read SciLog with it from now on; returns the new
        token_status(). keep=True keeps it (mode 600, ~/.eco/scilog_token); otherwise, and
        always on a shared account, it is held in this process only, for at most
        TEMPORARY_HOURS."""
        value = logs_scilog._clean(value)
        if value.count(".") != 2:
            raise ValueError("that is not a SciLog token (expected three dot-separated parts)")
        exp = logs_scilog.claims(value).get("exp")
        if exp and exp < time.time():
            raise ValueError("this token has already expired: log in to SciLog again and copy the new one")
        probe = logs_scilog.Reader(value, timeout=30)
        probe.get("/logbooks", {"limit": 1, "fields": {"id": True}})  # TokenError if SciLog refuses it
        if keep and not logs_scilog._shared_account():
            logs_scilog.save_token(value)
            self._forget_access()
            self.access = "stored"
        else:
            self._forget_access()
            self._temporary = (value, min(exp or float("inf"), time.time() + self.TEMPORARY_HOURS * 3600))
            self.access = "temporary"
        return self.token_status()

    def forget_token(self):
        """Log out: forget the personal token in use -- a lent one is dropped from this process,
        a kept one is deleted from disk -- and return the new token_status(). The beamline
        account is used next if its password is readable here; otherwise the page asks again.
        A token from $SCILOG_TOKEN cannot be forgotten from here."""
        if self.access != "temporary" and not logs_scilog._shared_account():
            for _ in range(3):  # the viewer's own file and eco's may both hold one
                _value, where = logs_scilog.token()
                if where is None:
                    break
                if where == "$SCILOG_TOKEN":
                    raise ValueError("this token comes from $SCILOG_TOKEN: unset it and start the viewer again")
                Path(where).unlink(missing_ok=True)
        self._forget_access()
        if logs_scilog.functional_available():
            self.access = "beamline"
        return self.token_status()

    # -- who is reading, and may they write --------------------------------------

    def me(self):
        """{"identity", "email", "roles", "writes", "why_not", "write_logbooks"}."""
        if self._me is None:
            reader = self.reader
            claims = logs_scilog.claims(reader.token)
            # as the beamline account too (as scilog.post() does): the page says so before saving
            as_beamline = reader.identity.startswith("the beamline account")
            email = claims.get("email", "") or (logs_scilog.FUNCTIONAL_USER if as_beamline else "")
            self._me = {"identity": reader.identity, "email": email, "roles": set(claims.get("roles") or ()),
                        "writes": True, "why_not": "", "write_logbooks": self.config.get("write_logbooks"),
                        "as_beamline": as_beamline, "access": self.access}
        return self._me

    def may_write_to(self, logbook_id):
        me = self.me()
        allowed = me["write_logbooks"]
        if not me["writes"]:
            return False, me["why_not"]
        if allowed != "all" and logbook_id not in (allowed or ()):
            return False, f"writing to this logbook is not switched on ({CONFIG_PATH}: \"write_logbooks\")"
        return True, ""

    def set_write_logbook(self, logbook_id, on=True):
        """Switch writing to one logbook on or off (in CONFIG_PATH): what the
        page's "Allow writing here" does, after the user confirmed it."""
        if not isinstance(logbook_id, str) or not _ID.match(logbook_id):
            raise ValueError("not a logbook id")
        me = self.me()
        if not me["writes"]:
            raise PermissionError(me["why_not"])
        allowed = self.config.get("write_logbooks")
        if allowed == "all":
            if on:
                return self._public_me()
            raise ValueError(f"all logbooks are switched on in {CONFIG_PATH}; edit it to switch single ones off")
        allowed = [x for x in (allowed or ()) if x != logbook_id] + ([logbook_id] if on else [])
        self.config["write_logbooks"] = allowed
        saved = load_config(self.config_path) if self.config_path else {}
        saved["write_logbooks"] = allowed
        if self.config_path:
            save_config(saved, self.config_path)
        self._me = None
        return self._public_me()

    def _public_me(self):
        return {k: v for k, v in self.me().items() if k != "roles"}

    def may_edit(self, raw):
        """As SciLog decides: the author, or a member of one of the post's update groups."""
        me = self.me()
        if not me["writes"]:
            return False
        return raw.get("createdBy") == me["email"] or bool(me["roles"] & set(raw.get("updateACL") or ()))

    def record(self, raw):
        """What the page gets of one post."""
        text = logs_scilog.html_to_text(raw.get("textcontent") or "")
        created, updated = raw.get("createdAt") or "", raw.get("updatedAt") or ""
        written = _epoch(created)
        order = raw.get("defaultOrder")
        at = order / 1e6 if isinstance(order, (int, float)) and order > 0 else written
        expires = _epoch(raw.get("expiresAt") or "")
        kids = [k for k in raw.get("subsnippets") or () if not k.get("deleted")]
        quote = next((k for k in kids if k.get("linkType") == "quote"), None)
        return {
            "id": raw["id"],
            "t": at,  # where SciLog places it (defaultOrder): the creation time, unless it was inserted
            "written": written,
            "inserted": abs(at - written) > 600,
            "order": order if isinstance(order, (int, float)) else None,
            "expires": expires,
            "comments": [self.child_record(k) for k in sorted((k for k in kids if k.get("linkType") == "comment"),
                                                              key=lambda k: k.get("createdAt") or "")],
            "quote": dict(self.child_record(quote), of=raw.get("_quote_of")) if quote else None,
            "shared": EVERYONE_LOGGED_IN in (raw.get("readACL") or ()),
            "groups": sorted(raw.get("readACL") or ()),
            "can_delete": self._safe_may_delete(raw),
            "created": created,
            "updated": updated,
            "edited": bool(updated and created and _epoch(updated) - _epoch(created) > 60),
            "author": raw.get("createdBy") or "",
            "editor": raw.get("updatedBy") or "",
            "tags": list(raw.get("tags") or ()),
            "html": content.clean_post(raw.get("textcontent") or "", raw.get("files")),
            "text": text,
            "title": _first_line(text),
            "can_edit": self._safe_may_edit(raw),
        }

    def child_record(self, raw):
        """A comment, or the copy of the post a reply quotes."""
        text = logs_scilog.html_to_text(raw.get("textcontent") or "")
        created, updated = raw.get("createdAt") or "", raw.get("updatedAt") or ""
        return {"id": raw["id"], "t": _epoch(created), "author": raw.get("createdBy") or "",
                "html": content.clean_post(raw.get("textcontent") or "", raw.get("files")), "text": text,
                "created": created, "updated": updated, "editor": raw.get("updatedBy") or "",
                "edited": bool(updated and created and _epoch(updated) - _epoch(created) > 60),
                "expires": _epoch(raw.get("expiresAt") or ""), "tags": list(raw.get("tags") or ()),
                "can_edit": raw.get("linkType") == "comment" and self._safe_may_edit(raw),
                "can_delete": raw.get("linkType") == "comment" and self._safe_may_delete(raw)}

    @staticmethod
    def _link_quotes(book, raws):
        """A reply's quote is a copy without a link to what it copies: find
        the original by its text, else by the copied expiry (SciLog's
        default, creation + 3 days)."""
        by_text = None
        for raw in raws:
            quote = next((k for k in raw.get("subsnippets") or () if k.get("linkType") == "quote" and not k.get("deleted")), None)
            if not quote:
                continue
            if by_text is None:
                by_text = {}
                for r in book["raw"].values():
                    by_text.setdefault((r.get("textcontent") or "").strip(), r["id"])
            found = by_text.get((quote.get("textcontent") or "").strip())
            if not found and quote.get("expiresAt"):
                born = _epoch(quote["expiresAt"]) - 3 * 86400
                found = next((r["id"] for r in book["raw"].values() if abs(_epoch(r.get("createdAt") or "") - born) < 2), None)
            raw["_quote_of"] = found if found != raw["id"] else None

    def _changed_by_children(self, book, since, already):
        """Posts of this logbook whose comments (or quote) changed since
        `since`: a comment does not touch its post's updatedAt."""
        if not since or not hasattr(self.reader, "children_since"):
            return []
        out = {}
        for kid in self.reader.children_since(since):
            parent = book["raw"].get(kid.get("parentId"))
            if parent is None:
                continue
            book["since"] = max(book["since"], kid.get("updatedAt") or "", kid.get("createdAt") or "")
            kids = [k for k in parent.get("subsnippets") or () if k["id"] != kid["id"]]
            parent["subsnippets"] = kids + [kid]
            if parent["id"] not in already:
                out[parent["id"]] = parent
        return list(out.values())

    def may_delete(self, raw):
        """As SciLog decides: a member of one of the post's delete groups."""
        me = self.me()
        return me["writes"] and bool(me["roles"] & set(raw.get("deleteACL") or ()))

    def _safe_may_delete(self, raw):
        try:
            return self.may_delete(raw)
        except Exception:
            return False

    def delete(self, logbook_id, post_id):
        """Delete a post in SciLog (it goes to the logbook's history, where
        SciLog can restore it); returns {"removed": id}."""
        raw, parent = self._raw_or_comment(logbook_id, post_id)
        ok, why = self.may_write_to(logbook_id)
        if not ok:
            raise PermissionError(why)
        if not self.may_delete(raw):
            raise PermissionError("SciLog lets only the members of this post's delete groups delete it")
        self.reader.delete_post(post_id)
        book = self.logbooks[logbook_id]
        if parent is not None:  # a comment: its post is shown again without it
            parent["subsnippets"] = [k for k in parent.get("subsnippets") or () if k["id"] != post_id]
            book["posts"][parent["id"]] = self.record(parent)
            return {"removed": post_id, "post": book["posts"][parent["id"]]}
        book["raw"].pop(post_id, None)
        book["posts"].pop(post_id, None)
        return {"removed": post_id}

    def _safe_may_edit(self, raw):
        try:
            return self.may_edit(raw)
        except Exception:
            return False

    def posts(self, logbook_id, since=None, newest=None, before=None):
        """As _posts, but answered from the copy kept here when SciLog cannot be reached."""
        try:
            return self._posts(logbook_id, since=since, newest=newest, before=before)
        except Exception as exc:
            from scilog_viewer import offline as _offline

            if not (_offline.unreachable(exc) and self.offline.has(logbook_id)):
                raise
            self.logbooks.pop(logbook_id, None)       # whatever was half-read of it
            if not self.offline.load(logbook_id):
                raise
            answer = self._posts(logbook_id)          # now out of the copy alone
            answer["offline"] = True
            return answer

    def _posts(self, logbook_id, since=None, newest=None, before=None):
        """{"posts": [...], "removed": [ids], "since": iso, "from": iso, "whole": bool}:
        everything the first time (since=None), afterwards what changed after `since`.

        With `newest` only that many posts are read, the newest ones -- or the newest
        written no later than `before`, which is the "from" of the piece before it. A long
        logbook is read from its end this way, a piece at a time, so that its last day can
        be shown while the rest is still coming. "from" is the oldest post held, where the
        next piece carries on; "whole" says whether the logbook's beginning has been
        reached, which it has as soon as a piece comes back shorter than it was asked for.
        A logbook already held whole is returned whole, `newest` or not."""
        with self._lock:
            lock = self._locks.setdefault(logbook_id, threading.Lock())
        with lock:
            book = self.logbooks.get(logbook_id)
            piece = bool(newest) and not (book and book["whole"])
            if book is None:
                book = {"posts": {}, "raw": {}, "since": "", "from": "", "whole": not piece}
                self.logbooks[logbook_id] = book
                changed = (self.reader.newest_posts(logbook_id, newest, before=before or None, children=True)
                           if piece else self.reader.posts(logbook_id, children=True))
            elif piece:
                bound = before or book["from"] or None
                asked = newest
                changed = self.reader.newest_posts(logbook_id, asked, before=bound, children=True)
                # Nothing in the piece that is not held already: more posts carry the instant it
                # ends on than fit in it. Ask for more at once -- stepping past that instant
                # instead would leave the posts sharing it out of the logbook for good.
                while bound and len(changed) == asked and not [r for r in changed if r["id"] not in book["raw"]]:
                    asked *= 4
                    changed = self.reader.newest_posts(logbook_id, asked, before=bound, children=True)
                # shorter than it was asked for: that was the logbook's beginning
                book["whole"] = len(changed) < asked
            else:
                old_since = book["since"]
                changed = self.reader.posts(logbook_id, updated_after=old_since, children=True) if old_since else []
                changed = list(changed) + self._changed_by_children(book, old_since, {r["id"] for r in changed})
            removed = []
            for r in changed:
                book["since"] = max(book["since"], r.get("updatedAt") or "", r.get("createdAt") or "")
                if r.get("deleted"):
                    book["posts"].pop(r["id"], None)
                    book["raw"].pop(r["id"], None)
                    removed.append(r["id"])
                else:
                    book["raw"][r["id"]] = r
                    book["posts"][r["id"]] = self.record(r)
            self._link_quotes(book, [r for r in changed if not r.get("deleted")])
            for r in changed:
                if not r.get("deleted") and r["id"] in book["posts"]:
                    book["posts"][r["id"]] = self.record(r)
            made = [r["createdAt"] for r in changed if r.get("createdAt")]
            if made:
                book["from"] = min([*made, book["from"]] if book["from"] else made)
            # by time, and by id where posts carry the same one, so that the order of a piece
            # is the order the same posts have in the whole logbook
            if piece or since is not None:
                ids = {r["id"] for r in changed if not r.get("deleted")}
                posts = sorted((book["posts"][i] for i in ids if i in book["posts"]), key=_in_order)
            else:
                posts = sorted(book["posts"].values(), key=_in_order)
            return {"posts": posts, "removed": removed, "since": book["since"],
                    "from": book["from"], "whole": book["whole"]}

    # -- writing ----------------------------------------------------------------------

    def _raw(self, logbook_id, post_id):
        if logbook_id not in self.logbooks:
            self.posts(logbook_id)
        raw = self.logbooks[logbook_id]["raw"].get(post_id)
        if raw is None:
            raise KeyError(f"no post {post_id} in this logbook")
        return raw

    def _raw_or_comment(self, logbook_id, snippet_id):
        """(snippet, None) for a post, (comment, its post) for a comment."""
        try:
            return self._raw(logbook_id, snippet_id), None
        except KeyError:
            pass
        for post in self.logbooks[logbook_id]["raw"].values():
            for kid in post.get("subsnippets") or ():
                if kid["id"] == snippet_id and kid.get("linkType") == "comment" and not kid.get("deleted"):
                    return kid, post
        raise KeyError(f"no post or comment {snippet_id} in this logbook")

    def _check_write(self, logbook_id, raw=None):
        ok, why = self.may_write_to(logbook_id)
        if not ok:
            raise PermissionError(why)
        if raw is not None and not self.may_edit(raw):
            raise PermissionError("SciLog lets you edit only your own posts (or those of a group you are in)")

    # -- tasks ----------------------------------------------------------------------------------
    # A logbook's to-do list. SciLog applies no edit period to tasks, so they can be changed
    # at any time; their order is SciLog's defaultOrder (as for posts), which the viewer sets
    # when a task is dragged. SciLog's own page lists them in creation order for now.

    #: room left between two tasks' orders when they are spread out again (µs, as SciLog's)
    TASK_STEP = 1_000_000

    def task_record(self, raw):
        order = raw.get("defaultOrder")
        if not isinstance(order, (int, float)):
            order = _epoch(raw.get("createdAt") or "") * 1e6
        return {"id": raw["id"], "text": raw.get("content") or "", "done": bool(raw.get("isDone")), "order": order,
                "author": raw.get("createdBy") or "", "created": raw.get("createdAt") or "",
                "editor": raw.get("updatedBy") or "", "updated": raw.get("updatedAt") or "",
                "can_edit": self._safe_may_edit(raw), "can_delete": self._safe_may_delete(raw)}

    def tasks(self, logbook_id):
        """{"tasks": [...]}: the logbook's tasks in their order."""
        if not _ID.match(logbook_id or ""):
            raise ValueError("not a logbook id")
        raws = self.reader.tasks(logbook_id)
        self._tasks[logbook_id] = {r["id"]: r for r in raws}
        records = sorted((self.task_record(r) for r in raws), key=lambda t: (t["order"], t["created"]))
        return {"tasks": records}

    def _task(self, logbook_id, task_id, edit=True):
        if not _ID.match(str(task_id)):
            raise ValueError("not a task id")
        ok, why = self.may_write_to(logbook_id)
        if not ok:
            raise PermissionError(why)
        if logbook_id not in self._tasks or task_id not in self._tasks[logbook_id]:
            self.tasks(logbook_id)
        raw = self._tasks[logbook_id].get(task_id)
        if raw is None:
            raise KeyError(f"no task {task_id} in this logbook")
        if edit and not self.may_edit(raw):
            raise PermissionError("SciLog lets you change only your own tasks (or those of a group you are in)")
        return raw

    def add_task(self, logbook_id, text, first=False):
        """A new task, at the end of the list (or at its top)."""
        text = (text or "").strip()
        if not text:
            raise ValueError("the task is empty")
        if not _ID.match(logbook_id or ""):
            raise ValueError("not a logbook id")
        ok, why = self.may_write_to(logbook_id)
        if not ok:
            raise PermissionError(why)
        book = self.reader.logbook(logbook_id)
        payload = {k: book[k] for k in ("ownerGroup", "accessGroups", "isPrivate") if book.get(k) is not None}
        payload.update(parentId=logbook_id, snippetType="task", content=text, isDone=False)
        current = self.tasks(logbook_id)["tasks"]
        if first and current:
            payload["defaultOrder"] = int(current[0]["order"] - self.TASK_STEP)
        elif current:  # after the last one, also when the list was reordered into the future
            payload["defaultOrder"] = int(max(current[-1]["order"] + self.TASK_STEP, time.time() * 1e6))
        self.reader.create_task(payload)
        return self.tasks(logbook_id)

    def update_task(self, logbook_id, task_id, text=None, done=None):
        """Change a task's text and/or whether it is done."""
        self._task(logbook_id, task_id)
        payload = {}
        if text is not None:
            if not text.strip():
                raise ValueError("the task is empty")
            payload["content"] = text.strip()
        if done is not None:
            payload["isDone"] = bool(done)
        if payload:
            self.reader.update_task(task_id, payload)
        return self.tasks(logbook_id)

    def move_task(self, logbook_id, task_id, before=None, after=None):
        """Put a task right before `before` (or after `after`, a task id) by giving it an order in
        between; where there is no room left, the list is spread out again first."""
        self._task(logbook_id, task_id)
        tasks = [t for t in self.tasks(logbook_id)["tasks"] if t["id"] != task_id]
        ids = [t["id"] for t in tasks]
        anchor = before or after
        if anchor not in ids:
            raise KeyError(f"no task {anchor} in this logbook")
        i = ids.index(anchor) + (0 if before else 1)  # the moved task's place in `tasks`
        lo = tasks[i - 1]["order"] if i > 0 else None
        hi = tasks[i]["order"] if i < len(tasks) else None
        if lo is not None and hi is not None and hi - lo < 2:
            # spread out, keeping the order: only the tasks whose order changes are written --
            # which needs the right to change each of them (all of them, or none is touched)
            if not all(t["can_edit"] for t in tasks):
                raise PermissionError("there is no room between these two tasks, and making room would change "
                                      "tasks SciLog does not let you change; move them the other way round")
            for n, t in enumerate(tasks):
                new = int(tasks[0]["order"]) + n * self.TASK_STEP
                if t["order"] != new:
                    self.reader.update_task(t["id"], {"defaultOrder": new})
                    t["order"] = new
            lo = tasks[i - 1]["order"] if i > 0 else None
            hi = tasks[i]["order"] if i < len(tasks) else None
        if lo is None:
            order = hi - self.TASK_STEP
        elif hi is None:
            order = lo + self.TASK_STEP
        else:
            order = lo + (hi - lo) // 2
        self.reader.update_task(task_id, {"defaultOrder": int(order)})
        return self.tasks(logbook_id)

    def delete_task(self, logbook_id, task_id):
        raw = self._task(logbook_id, task_id, edit=False)
        if not self.may_delete(raw):
            raise PermissionError("SciLog lets only the members of this task's delete groups delete it")
        self.reader.delete_task(task_id)
        return self.tasks(logbook_id)

    # -- SciLog's views (dashboard layouts) -------------------------------------------------

    def views(self, logbook_id):
        """The views SciLog offers for this logbook (its own and its
        location's), each with its panels in words, plus the logbooks this
        reader knows by name."""
        if not _ID.match(logbook_id or ""):
            raise ValueError("not a logbook id")
        lb = self.reader.logbook(logbook_id)
        parents = [logbook_id] + ([lb["location"]] if _ID.match(str(lb.get("location") or "")) else [])
        names = {row["id"]: row["name"] for row in self.list_logbooks()}
        rows = [r for r in self.reader.views(parents) if not r.get("deleted")]
        me = self.me()
        return {"views": [view_summary(r, logbook_id, names) for r in scilog_order(rows, logbook_id)],
                "logbooks": [{"id": k, "name": v} for k, v in sorted(names.items(), key=lambda kv: kv[1].lower())],
                "can_edit": self.may_write_to(logbook_id)[0],
                # what the "who can see / change it" menus choose from
                "access": {"me": me["email"], "logbook_read": _readers(lb), "logbook_edit": _editors(lb),
                           "everyone": EVERYONE_LOGGED_IN}}

    # -- who can see and change a view, a new view, the view SciLog opens first ---------------

    #: "who can see it" and "who can change it", as the page offers them
    VIEW_READ = ("me", "logbook", "everyone")
    VIEW_EDIT = ("me", "logbook")

    def set_view_access(self, logbook_id, view_id, version, read=None, edit=None):
        """Who can see a view (its readACL: you, the logbook's readers, everyone logged in)
        and who can change it (updateACL: you, or the logbook's writers). SciLog allows the
        first to whoever may change the view, the second to its admin groups only."""
        if read not in (None, *self.VIEW_READ) or edit not in (None, *self.VIEW_EDIT) or (read is None and edit is None):
            raise ValueError("choose who can see it or who can change it")
        raw = self._view_for_change(logbook_id, view_id, version)
        lb, me = self.reader.logbook(logbook_id), self.me()["email"]
        payload = {}
        if read:
            payload["readACL"] = {"me": [me], "logbook": _readers(lb), "everyone": sorted({*_readers(lb), EVERYONE_LOGGED_IN})}[read]
        if edit:
            payload["updateACL"] = [me] if edit == "me" else _editors(lb)
        self.reader.update_view(view_id, payload)
        names = {row["id"]: row["name"] for row in self.list_logbooks()}
        return view_summary(self.reader.view(view_id), logbook_id, names)

    def create_view(self, logbook_id, name, from_view=None, read="logbook"):
        """A new view of this logbook: a copy of another (its panels and layout) or SciLog's
        default layout (tasks beside the logbook). SciLog's page lists it last."""
        self._check_write(logbook_id)
        name = str(name or "").strip()[:120]
        if not name:
            raise ValueError("a view needs a name")
        if read not in self.VIEW_READ:
            raise ValueError("choose who can see it")
        lb = self.reader.logbook(logbook_id)
        if from_view:
            if not _ID.match(str(from_view)):
                raise ValueError("not a view id")
            source = self.reader.view(from_view)
            if source.get("parentId") not in (logbook_id, lb.get("location")):
                raise PermissionError("that view does not belong to this logbook")
            configuration = json.loads(json.dumps(source.get("configuration") or {}))
            description = source.get("description") or ""
        else:
            configuration, description = default_view_configuration(logbook_id), ""
        configuration["isTemplate"] = False
        payload = {"name": name, "description": description, "snippetType": "view", "parentId": logbook_id,
                   "configuration": configuration}
        if lb.get("location"):
            payload["location"] = lb["location"]
        if read != "logbook":   # left out, SciLog gives it the logbook's readers (and the creator)
            me = self.me()["email"]
            payload["readACL"] = [me] if read == "me" else sorted({*_readers(lb), EVERYONE_LOGGED_IN, me})
        made = self.reader.create_view(payload)
        names = {row["id"]: row["name"] for row in self.list_logbooks()}
        return view_summary(self.reader.view(made["id"]), logbook_id, names)

    def make_first(self, logbook_id, view_id, version):
        """Put a view where SciLog's page opens: SciLog shows the oldest of a logbook's views
        first, so a new copy would come last. Instead this view and the first one trade their
        names and panels; who can see and change them stays with their places. Returns the id
        that now holds this view's panels."""
        raw = self._view_for_change(logbook_id, view_id, version)
        rows = [r for r in self.reader.views([logbook_id]) if not r.get("deleted")]
        first = scilog_order(rows, logbook_id)[0] if rows else None
        if first is None or first["id"] == view_id:
            raise ValueError("this view is already the one SciLog opens first")
        first = self._view_for_change(logbook_id, first["id"], None)
        keep = ("name", "description", "configuration")
        self.reader.update_view(first["id"], {k: raw.get(k) for k in keep if raw.get(k) is not None})
        self.reader.update_view(view_id, {k: first.get(k) for k in keep if first.get(k) is not None})
        return {"first": first["id"], "moved": view_id}

    def _view_for_change(self, logbook_id, view_id, version):
        self._check_write(logbook_id)
        if not _ID.match(view_id or ""):
            raise ValueError("not a view id")
        raw = self.reader.view(view_id)
        if raw.get("parentId") not in (logbook_id, self.reader.logbook(logbook_id).get("location")):
            raise PermissionError("this view does not belong to this logbook")
        if version and view_version(raw) != version:
            raise RuntimeError("the view was changed meanwhile (in SciLog or by someone else): reload the list")
        self._backup_view(raw)
        return raw

    def _backup_view(self, raw):
        folder = self.cache_dir.parent / "scilog_view_backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = folder / f"{raw['id']}-{stamp}.json"
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(raw, f, indent=1)
        return path

    def change_view(self, logbook_id, view_id, version, changes):
        """Rename a view, or change its panels' titles, tags and other
        logbooks; returns the view as the page shows it."""
        raw = self._view_for_change(logbook_id, view_id, version)
        payload = apply_view_changes(raw, changes or {})
        self.reader.update_view(view_id, payload)
        names = {row["id"]: row["name"] for row in self.list_logbooks()}
        return view_summary(self.reader.view(view_id), logbook_id, names)

    def remove_view(self, logbook_id, view_id, version):
        raw = self._view_for_change(logbook_id, view_id, version)
        self.reader.delete_view(view_id)
        return {"deleted": view_id, "name": raw.get("name")}

    # -- what the reader chose last, kept in SciLog (its user-preferences) ---------------------

    #: what the page's view menu can choose: all posts, mine, one tag, or one of SciLog's views
    VIEW_CHOICE = re.compile(r"^(all|mine|tag:[^\x00-\x1f]{1,200}|sv:[0-9a-f]{24})$")

    def _user_id(self):
        reader = self.reader
        if getattr(self, "_user", (None,))[0] is not reader:
            self._user = (reader, reader.me()["id"])
        return self._user[1]

    def _preferences(self):
        rows = self.reader.preferences(self._user_id())
        return rows[0] if rows else None

    def preferences(self):
        """{"last_view": {logbook id: choice}}, as kept in SciLog for this user."""
        mine = (self._preferences() or {}).get("scilogViewer") or {}
        return {"last_view": dict(mine.get("lastView") or {})}

    def remember_view(self, logbook_id, choice):
        """Keep in SciLog which view this user last chose for this logbook."""
        if not _ID.match(logbook_id or ""):
            raise ValueError("not a logbook id")
        if not isinstance(choice, str) or not self.VIEW_CHOICE.match(choice):
            raise ValueError("not a view the page offers")
        record = self._preferences()
        mine = dict((record or {}).get("scilogViewer") or {})
        last = dict(mine.get("lastView") or {})
        if last.get(logbook_id) != choice:
            last[logbook_id] = choice
            mine["lastView"] = last
            if record:
                self.reader.update_preferences(record["id"], {"scilogViewer": mine})
            else:
                self.reader.create_preferences({"userId": self._user_id(), "collections": [], "scilogViewer": mine})
        return {"last_view": last}

    def for_editor(self, logbook_id, post_id):
        """The post (or comment) as the editor opens it."""
        raw, _ = self._raw_or_comment(logbook_id, post_id)
        self._check_write(logbook_id, raw)
        return {"html": content.editor_html(raw.get("textcontent") or "", raw.get("files")), "tags": list(raw.get("tags") or ()),
                "updated": raw.get("updatedAt") or ""}

    def upload(self, logbook_id, post_id, filename, data, content_type=None):
        """Upload a file to SciLog at once (not only when the post is saved),
        with the access of the post or else the logbook; returns what the
        editor inserts."""
        raw = self._raw(logbook_id, post_id) if post_id else None
        self._check_write(logbook_id, raw)
        if len(data) > MAX_UPLOAD:
            raise ValueError(f"{filename} is larger than {MAX_UPLOAD // 2**20} MB")
        content_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        acl = raw or self.reader.logbook(logbook_id)
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else content_type.split("/")[-1]
        is_image = content_type.startswith("image/")
        fields = {k: acl[k] for k in ("ownerGroup", "accessGroups", "isPrivate") if acl.get(k) is not None}
        fields["fileExtension"] = content_type.split("/")[1] if is_image else ext
        snippet = self.reader.upload_file(data, filename, content_type, fields)
        container = {"fileHash": str(uuid.uuid4()), "fileId": snippet["id"], "accessHash": snippet.get("accessHash"),
                     "fileExtension": content_type if is_image else f"file/{ext}"}
        self.uploads[snippet["id"]] = container
        return {"fileId": snippet["id"], "url": f"{'img' if is_image else 'file'}/{snippet['id']}", "name": filename,
                "image": is_image}

    def _known_files(self, raw):
        known = {f["fileId"]: f for f in (raw or {}).get("files") or () if f.get("fileId")}
        return {**self.uploads, **known}

    #: the longest edit period a new post may be given, in days
    MAX_EDIT_DAYS = 3650

    def _insert_order(self, logbook_id, after_id=None, before_id=None):
        """A defaultOrder right after `after_id` (or right before
        `before_id`) in SciLog's order: a post placed there after the fact."""
        book = self.logbooks.get(logbook_id) or {}
        orders = sorted(r.get("defaultOrder") for r in (book.get("raw") or {}).values()
                        if isinstance(r.get("defaultOrder"), (int, float)))
        anchor = (book.get("raw") or {}).get(after_id or before_id)
        if anchor is None or not isinstance(anchor.get("defaultOrder"), (int, float)):
            raise ValueError("the post to insert next to is not known")
        if before_id:
            b = anchor["defaultOrder"]
            earlier = [o for o in orders if o < b]
            a = earlier[-1] if earlier else b - 2_000_000  # before the very first post: a second earlier
        else:
            a = anchor["defaultOrder"]
            later = [o for o in orders if o > a]
            if not later:
                return None  # the last post: a new post goes after it anyway
            b = later[0]
        if b - a < 2:
            raise ValueError("there is no room between these two posts")
        return int(a + (b - a) // 2)

    def save(self, logbook_id, post_id, html, tags, expected_updated=None, edit_days=None, after=None, before=None,
             comment_on=None, reply_to=None):
        """Create (post_id None) or update a post from the editor's HTML;
        returns the post as the page shows it. With expected_updated, an
        update is refused if the post was changed meanwhile. A new post can
        be given an edit period (days; SciLog's own default is 3) and be
        placed right after another post (`after`, a post id).

        As SciLog's own page writes them: `comment_on` (a post id) makes it a
        comment under that post (the post is returned); `reply_to` a new post
        at the end that quotes that post, i.e. carries a copy of it."""
        raw, parent = self._raw_or_comment(logbook_id, post_id) if post_id else (None, None)
        self._check_write(logbook_id, raw)
        for target in (comment_on, reply_to):
            if target and not _ID.match(str(target)):
                raise ValueError("not a post id")
        on = self._raw(logbook_id, comment_on or reply_to) if (comment_on or reply_to) else None
        textcontent, files = content.to_scilog(html, self._known_files(raw))
        if not textcontent.strip():
            raise ValueError("the post is empty")
        tags = [t.strip() for t in tags or () if t and t.strip()]
        if raw is None:
            payload = {"snippetType": "paragraph", "linkType": "paragraph", "parentId": logbook_id,
                       "textcontent": textcontent, "files": files, "tags": tags}
            if comment_on:
                payload.update(linkType="comment", parentId=comment_on)
            if edit_days is not None:
                days = float(edit_days)
                if not 0 < days <= self.MAX_EDIT_DAYS:
                    raise ValueError(f"the edit period must be between 1 and {self.MAX_EDIT_DAYS} days")
                until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)
                payload["expiresAt"] = until.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            if (after or before) and not comment_on:
                if not _ID.match(str(after or before)):
                    raise ValueError("not a post id")
                order = self._insert_order(logbook_id, after_id=after, before_id=before)
                if order is not None:
                    payload["defaultOrder"] = order
            new = self.reader.create_post(payload)
            post_id = new["id"]
            if reply_to:
                quoted = self.reader.post(reply_to)
                copy = {k: quoted[k] for k in ("textcontent", "files", "tags", "expiresAt", "isPrivate") if k in quoted}
                self.reader.create_post({**copy, "snippetType": "paragraph", "linkType": "quote", "parentId": post_id})
        else:
            current = self.reader.post(post_id)
            if expected_updated and current.get("updatedAt") and current["updatedAt"] != expected_updated:
                raise RuntimeError(f"the post was changed meanwhile (by {current.get('updatedBy')} at "
                                   f"{current.get('updatedAt')}); reload it before saving")
            self.reader.update_post(post_id, {"textcontent": textcontent, "files": files, "tags": tags})
        for f in files:
            self.uploads.pop(f["fileId"], None)
        if comment_on or parent is not None:  # a comment: the post it belongs to, with it
            return self._reread(logbook_id, comment_on or parent["id"])
        return self._reread(logbook_id, post_id)

    def _reread(self, logbook_id, post_id):
        """The post as the page shows it, after a write: what changed since
        the last look is read. A logbook not read here (one posted to from
        another) is not read for it: the post alone is."""
        if logbook_id not in self.logbooks:
            return self.record(self._loose(logbook_id, post_id))
        book = self.logbooks.get(logbook_id)
        self.posts(logbook_id, book["since"] if book else None)
        return self.logbooks[logbook_id]["posts"][post_id]

    def _loose(self, logbook_id, post_id):
        """A post of a logbook not read here, straight from SciLog (without its comments)."""
        raw = self.reader.post(post_id)
        if raw.get("parentId") != logbook_id or raw.get("deleted"):
            raise KeyError(f"no post {post_id} in this logbook")
        return raw

    def save_to(self, target, html, tags, edit_days=None, also_in=None, share=False):
        """A new post written in one logbook's editor, posted to `target` (any logbook
        writing is switched on for), and optionally a copy of it to `also_in` (the
        logbook the editor was opened in), and shared with everyone logged in.

        Files uploaded while writing got the access of the logbook the editor was
        opened in; they are made readable by the target's readers too, or its
        readers would see the post with broken images. Returns {"post", "copy"}."""
        for lb in (target, also_in):
            if lb is not None and not _ID.match(str(lb)):
                raise ValueError("not a logbook id")
        if also_in == target:
            also_in = None
        self._check_write(target)
        if also_in:
            self._check_write(also_in)
        uploads = dict(self.uploads)              # save() lets go of them: the copy needs them too
        post = self.save(target, None, html, tags, None, edit_days)
        files = {f["fileId"] for f in self.reader.post(post["id"]).get("files") or () if f.get("fileId")}
        if files:
            book = self.reader.logbook(target)
            readers = book.get("readACL") if isinstance(book.get("readACL"), list) else \
                [g for g in [book.get("ownerGroup"), *(book.get("accessGroups") or ())] if g]
            for f in files:
                acl = list(self.reader.file_snippet(f).get("readACL") or ())
                if not set(readers) <= set(acl):
                    self.reader.set_read_acl("filesnippet", f, sorted(set(acl) | set(readers)))
        copy = None
        if also_in:
            self.uploads.update({k: v for k, v in uploads.items() if k in files})
            copy = self.save(also_in, None, html, tags, None, edit_days)
        if share:
            post = self.share(target, post["id"])
            if copy:
                copy = self.share(also_in, copy["id"])
        return {"post": post, "copy": copy}

    def share(self, logbook_id, post_id, on=True):
        """Make a post readable by everyone logged in to SciLog (any PSI
        account), or no longer: its attachments, its comments and the post
        itself, in that order, so the post is never visible with a broken
        image. SciLog allows this to whoever may change the post, also after
        its edit period."""
        raw = self._raw(logbook_id, post_id) if logbook_id in self.logbooks else self._loose(logbook_id, post_id)
        self._check_write(logbook_id, raw)
        current = self.reader.post(post_id)

        def flip(acl):
            acl = list(acl or ())
            new = sorted(set(acl) | {EVERYONE_LOGGED_IN}) if on else [g for g in acl if g != EVERYONE_LOGGED_IN]
            return new if set(new) != set(acl) else None

        for f in {f.get("fileId") for f in current.get("files") or () if f.get("fileId")}:
            new = flip(self.reader.file_snippet(f).get("readACL"))
            if new is not None:
                self.reader.set_read_acl("filesnippet", f, new)
        for kid in raw.get("subsnippets") or ():
            new = flip(kid.get("readACL"))
            if new is not None:
                self.reader.set_read_acl("basesnippets", kid["id"], new)
                kid["readACL"] = new
        new = flip(current.get("readACL"))
        if new is not None:
            self.reader.set_read_acl("basesnippets", post_id, new)
            raw["readACL"] = new
        elif current.get("readACL") is not None:
            raw["readACL"] = list(current["readACL"])
        record = self.record(raw)
        if logbook_id in self.logbooks:
            self.logbooks[logbook_id]["posts"][post_id] = record
        return record

    def set_heading(self, logbook_id, post_id, index, level):
        """Change one heading's level in place (from the outline)."""
        raw = self._raw(logbook_id, post_id)
        self._check_write(logbook_id, raw)
        current = self.reader.post(post_id)
        text = content.set_heading(current.get("textcontent") or "", index, level)
        self.reader.update_post(post_id, {"textcontent": text})
        return self._reread(logbook_id, post_id)

    def _cached(self, kind, file_id, fetch):
        """(bytes, content type, name) from the cache, else fetched and kept."""
        path = self.cache_dir / file_id
        meta = path.with_suffix(".json")
        if path.exists() and meta.exists():
            info = json.loads(meta.read_text())
            return path.read_bytes(), info["type"], info.get("name")
        data, ctype, name = fetch(file_id)
        try:
            self.cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            for target, payload in ((path, data), (meta, json.dumps({"type": ctype, "name": name}).encode())):
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(payload)
        except OSError:
            pass
        return data, ctype, name

    def image(self, file_id):
        return self._cached("img", file_id, lambda i: (*self.reader.image(i), None))

    def file(self, file_id):
        return self._cached("file", file_id, self.reader.file)


# -- handlers ---------------------------------------------------------------------


class _Base(tornado.web.RequestHandler):
    @property
    def app(self):
        return self.settings["scilog_app"]

    def authorized(self):
        given = self.get_query_argument("token", None) or self.get_cookie(COOKIE)
        return bool(given) and hmac.compare_digest(given, self.app.token)

    def local_host(self):
        """The page was asked for by a local name. A web site that points its
        own domain at 127.0.0.1 (DNS rebinding) is turned away here: its
        requests carry its own name in Host."""
        host = self.request.host.rsplit(":", 1)[0] if not self.request.host.startswith("[") else self.request.host.split("]")[0] + "]"
        return host in ("localhost", "127.0.0.1", "[::1]")

    def prepare(self):
        if not self.local_host():
            raise tornado.web.HTTPError(403, reason="not a local address: open the viewer as http://localhost:<port>/")
        if not self.authorized():
            raise tornado.web.HTTPError(403, reason="no valid key: open the address the viewer printed when it started")

    def set_default_headers(self):
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Referrer-Policy", "no-referrer")

    async def blocking(self, fn, *args):
        return await IOLoop.current().run_in_executor(self.app.pool, fn, *args)

    def write_error(self, status_code, **kwargs):
        exc = kwargs.get("exc_info", (None, None))[1]
        self.finish({"error": f"{type(exc).__name__}: {exc}" if exc and status_code >= 500 else self._reason})


_REFUSED_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>SciLog viewer: not opened</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:40em;margin:3em auto;padding:0 16px;color:#1d1f23;background:#fff}}
code{{background:#f2f3f5;padding:0 4px;border-radius:3px}}@media(prefers-color-scheme:dark){{body{{color:#e3e5e8;background:#15171b}}
code{{background:#22252b}}}}</style></head><body><h1>The SciLog viewer did not open</h1>{body}</body></html>"""


class _Index(_Base):
    """The page. It refuses with an explanation rather than a bare 403: the two refusals that
    happen in practice are an address with an old key and an address by the machine's name."""

    def prepare(self):
        if not self.local_host():  # the token it checks itself, to set the cookie
            self.refuse(
                f"<p>It was asked for as <code>{html.escape(self.request.host)}</code>. For your safety it only "
                "answers to <code>localhost</code> (or <code>127.0.0.1</code>), so that no web site can reach it.</p>"
                f"<p>Open <code>http://localhost:{self.app.port}/?token=…</code> as the viewer printed it. "
                "From another computer, forward the port first: "
                f"<code>ssh -L {self.app.port}:localhost:{self.app.port} {html.escape(socket.gethostname())}</code>, "
                "then open the printed address there.</p>")

    def refuse(self, body):
        self.set_status(403)
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-store")
        self.finish(_REFUSED_PAGE.format(body=body))

    def stale(self):
        self.refuse(
            "<p>This address carries a key this viewer does not know. Every start of the viewer has a new key, "
            "so this is most likely an address from an earlier start: from the browser's history, a bookmark or "
            "a tab left open. On a shared console it can also be another user's viewer on this port.</p>"
            "<p>Open the address the viewer printed <b>this time</b> (the program prints it when it starts; "
            "it may be on another port than before). Bookmark the page itself, not that address.</p>")

    def get(self):
        if self._finished:
            return
        token = self.get_query_argument("token", None)
        if token is not None:
            if not hmac.compare_digest(token, self.app.token):
                self.stale()
                return
            self.set_cookie(COOKIE, token, httponly=True, samesite="Strict", expires_days=30)
            self.redirect("/" + (f"#{self.get_query_argument('go')}" if self.get_query_argument("go", None) else ""))
            return
        if not self.authorized():
            self.stale()
            return
        self.set_header("Cache-Control", "no-store")
        with open(os.path.join(STATIC_DIR, "index.html"), "rb") as f:
            self.finish(f.read())


class _Static(tornado.web.StaticFileHandler):
    def set_extra_headers(self, path):
        # checked again on every load (ETag): an updated eco reaches the page at once
        self.set_header("Cache-Control", "no-cache")


class _Alive(_Base):
    """Is a viewer already here, and is it still here?

    The one answer given without the key, because it is no answer: its own name and the
    port it listens on, nothing of SciLog's and nothing of yours. A second start asks it
    before taking a port of its own, and the page asks it while the server is away, to
    know when it is back.
    """

    def prepare(self):
        if not self.local_host():
            raise tornado.web.HTTPError(403, reason="not a local address")

    def get(self):
        self.set_header("Cache-Control", "no-store")
        self.finish({"scilog_viewer": True, "port": self.app.port})


class _Me(_Base):
    async def get(self):
        self.finish(await self.blocking(self.app.store._public_me))


class _Write(_Base):
    """Writes need a header a plain form or another site's page cannot set,
    and must come from this server's own page."""

    def prepare(self):
        super().prepare()
        if self.request.headers.get("X-Eco-Scilog") != "1":
            raise tornado.web.HTTPError(403, reason="missing X-Eco-Scilog header")
        origin = self.request.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != self.request.host:
            raise tornado.web.HTTPError(403, reason="foreign origin")

    async def run(self, fn, *args):
        try:
            self.finish(await self.blocking(fn, *args))
        except content.Unresolved as exc:
            self.set_status(400)
            self.finish({"error": f"not saved: {exc}"})
        except PermissionError as exc:
            self.set_status(403)
            self.finish({"error": str(exc)})
        except (KeyError, ValueError, RuntimeError, logs_scilog.TokenError) as exc:
            self.set_status(409 if "changed meanwhile" in str(exc) else 400)
            self.finish({"error": str(exc).strip("'")})

    def body(self):
        try:
            return json.loads(self.request.body or b"{}")
        except ValueError:
            raise tornado.web.HTTPError(400, reason="not JSON")


class _Edit(_Base):
    async def get(self, post_id):
        logbook = self.get_query_argument("logbook")
        try:
            self.finish(await self.blocking(self.app.store.for_editor, logbook, post_id))
        except PermissionError as exc:
            self.set_status(403)
            self.finish({"error": str(exc)})
        except KeyError as exc:
            self.set_status(404)
            self.finish({"error": str(exc).strip("'")})


class _Upload(_Write):
    async def post(self):
        files = self.request.files.get("file") or []
        if not files:
            raise tornado.web.HTTPError(400, reason="no file")
        f = files[0]
        await self.run(self.app.store.upload, self.get_query_argument("logbook"), self.get_query_argument("post", None),
                       f["filename"] or "file", f["body"], f.get("content_type"))


class _Save(_Write):
    async def post(self):
        b = self.body()
        await self.run(self.app.store.save, b.get("logbook"), None, b.get("html", ""), b.get("tags"),
                       None, b.get("edit_days"), b.get("after"), b.get("before"), b.get("comment_on"), b.get("reply_to"))

    async def patch(self, post_id):
        b = self.body()
        await self.run(self.app.store.save, b.get("logbook"), post_id, b.get("html", ""), b.get("tags"), b.get("updated"))


class _Tasks(_Base):
    async def get(self):
        try:
            self.finish(await self.blocking(self.app.store.tasks, self.get_query_argument("logbook")))
        except ValueError as exc:
            self.set_status(400)
            self.finish({"error": str(exc)})


class _TaskWrite(_Write):
    async def post(self, task_id=None, action=None):
        b = self.body()
        store, lb = self.app.store, b.get("logbook")
        if task_id is None:
            await self.run(store.add_task, lb, b.get("text", ""), bool(b.get("first")))
        elif action == "delete":
            await self.run(store.delete_task, lb, task_id)
        elif action == "move":
            await self.run(store.move_task, lb, task_id, b.get("before"), b.get("after"))
        else:
            await self.run(store.update_task, lb, task_id, b.get("text"), b.get("done"))


class _SaveTo(_Write):
    async def post(self):
        b = self.body()
        await self.run(self.app.store.save_to, b.get("target"), b.get("html", ""), b.get("tags"), b.get("edit_days"),
                       b.get("also_in"), bool(b.get("share")))


class _Heading(_Write):
    async def post(self, post_id):
        b = self.body()
        await self.run(self.app.store.set_heading, b.get("logbook"), post_id, int(b.get("index", -1)), b.get("level", ""))


class _Delete(_Write):
    async def post(self, post_id):
        await self.run(self.app.store.delete, self.body().get("logbook"), post_id)


class _Share(_Write):
    async def post(self, post_id):
        b = self.body()
        await self.run(self.app.store.share, b.get("logbook"), post_id, bool(b.get("on", True)))


class _Views(_Base):
    async def get(self):
        try:
            self.finish(await self.blocking(self.app.store.views, self.get_query_argument("logbook")))
        except (ValueError, PermissionError, RuntimeError, logs_scilog.TokenError) as exc:
            self.set_status(400)
            self.finish({"error": str(exc)})


class _View(_Write):
    async def post(self, view_id, action=None):
        b = self.body()
        if action == "delete":
            await self.run(self.app.store.remove_view, b.get("logbook"), view_id, b.get("version"))
        else:
            await self.run(self.app.store.change_view, b.get("logbook"), view_id, b.get("version"), b.get("changes"))


class _Prefs(_Base):
    async def get(self):
        try:
            self.finish(await self.blocking(self.app.store.preferences))
        except Exception as exc:  # no SciLog, no record: the page keeps its own copy
            self.set_status(400)
            self.finish({"error": str(exc).strip("'")})


class _PrefsView(_Write):
    async def post(self):
        b = self.body()
        await self.run(self.app.store.remember_view, b.get("logbook"), b.get("view"))


class _ViewNew(_Write):
    async def post(self):
        b = self.body()
        await self.run(self.app.store.create_view, b.get("logbook"), b.get("name"), b.get("from"), b.get("read") or "logbook")


class _ViewMore(_Write):
    async def post(self, view_id, action):
        b = self.body()
        if action == "access":
            await self.run(self.app.store.set_view_access, b.get("logbook"), view_id, b.get("version"), b.get("read"), b.get("edit"))
        else:
            await self.run(self.app.store.make_first, b.get("logbook"), view_id, b.get("version"))


class _Token(_Base):
    async def get(self):
        self.finish(await self.blocking(self.app.store.token_status))


class _TokenSet(_Write):
    """The token comes from the page: the same checks as for writes."""

    async def post(self):
        b = self.body()
        await self.run(self.app.store.set_token, str(b.get("token") or ""), bool(b.get("keep", True)))


class _TokenForget(_Write):
    """Log out: forget the personal token in use."""

    async def post(self):
        await self.run(self.app.store.forget_token)


class _Access(_Write):
    """Read SciLog as the beamline account or with the stored personal token."""

    async def post(self):
        await self.run(self.app.store.choose_access, str(self.body().get("kind") or ""))


class _WriteLogbook(_Write):
    async def post(self):
        b = self.body()
        await self.run(self.app.store.set_write_logbook, b.get("logbook"), bool(b.get("on", True)))


class _Offline(_Base):
    """The copies kept on this computer: what is kept, and how a copy being made is going."""

    async def get(self):
        store = self.app.store
        books, reachable, why = [], True, ""
        try:
            books = await self.blocking(store.list_logbooks)
            reachable = not all(b.get("offline") for b in books) or not books
        except Exception as exc:
            reachable, why = False, str(exc)
        self.finish({"rows": store.offline.rows(), "books": books, "reachable": reachable, "why": why,
                     "free": store.offline.free(), "where": str(store.offline.where), "job": store.offline.job})


class _OfflineKeep(_Write):
    """Keep the checked logbooks here and drop the rest.

    The copying itself runs beside the answer, because a logbook of a few thousand posts
    with its figures takes minutes, not milliseconds: this says yes at once and the page
    follows it with /api/offline, which carries the job.
    """

    async def post(self):
        store = self.app.store
        body = self.body()
        keep = [i for i in (body.get("keep") or []) if _ID.match(str(i))]
        with_files = bool(body.get("files", True))
        if store.offline.job and not store.offline.job.get("ended"):
            raise tornado.web.HTTPError(409, reason="a copy is being made already")
        for row in store.offline.rows():
            if row["id"] not in keep:
                await self.blocking(store.offline.drop, row["id"])
        if not keep:
            self.finish({"ok": True, "job": None})
            return
        store.offline.job = {"doing": "starting", "done": 0, "of": 0, "logbook": keep[0],
                             "left": len(keep), "error": "", "ended": False}
        IOLoop.current().run_in_executor(self.app.pool, _keep_them, store, keep, with_files)
        self.finish({"ok": True, "job": store.offline.job})


def _keep_them(store, keep, with_files):
    """One logbook after another, in the pool, with the job saying where it is."""
    job = store.offline.job
    for n, logbook_id in enumerate(keep):
        job.update(logbook=logbook_id, left=len(keep) - n, done=0, of=0, doing="starting")

        def note(doing, done, of, _job=job):
            _job.update(doing=doing, done=done, of=of)

        try:
            store.offline.keep(logbook_id, with_files=with_files, note=note)
        except Exception as exc:
            job["error"] = f"{(store.offline._read(logbook_id) or {}).get('name') or logbook_id}: {exc}"
            break
    job.update(ended=True, doing="done")


class _Logbooks(_Base):
    async def get(self):
        self.finish({"logbooks": await self.blocking(self.app.store.list_logbooks)})


class _Posts(_Base):
    async def get(self):
        logbook = self.get_query_argument("logbook")
        if not _ID.match(logbook):
            raise tornado.web.HTTPError(400, reason="not a logbook id")
        since = self.get_query_argument("since", None)
        # a piece from the end: how many posts, and where the piece before it stopped
        newest = self.get_query_argument("newest", None)
        before = self.get_query_argument("before", None)
        if newest is not None:
            try:
                newest = min(max(int(newest), 1), 5000)
            except ValueError:
                raise tornado.web.HTTPError(400, reason="newest is a number of posts")
        if before and not _ISO.match(before):
            raise tornado.web.HTTPError(400, reason="before is a time as SciLog writes it")
        self.set_header("Cache-Control", "no-store")
        self.finish(await self.blocking(self.app.store.posts, logbook, since, newest, before))


class _Image(_Base):
    async def get(self, file_id):
        data, ctype, _name = await self.blocking(self.app.store.image, file_id)
        if not ctype.startswith("image/"):
            raise tornado.web.HTTPError(415)
        self.set_header("Content-Type", ctype)
        self.set_header("Cache-Control", "private, max-age=86400")
        self.finish(data)


_FRAME_ZOOM = None


def _frame_zoom():
    """The script put into every plot (static/frame-zoom.js): a picture clicked in it is shown in the
    viewer's lightbox, or zoomed in the plot's own tab."""
    global _FRAME_ZOOM
    if _FRAME_ZOOM is None:
        try:
            with open(os.path.join(STATIC_DIR, "frame-zoom.js"), "rb") as f:
                _FRAME_ZOOM = b"<script>" + f.read().replace(b"</", b"<\\/") + b"</script>"
        except OSError:
            _FRAME_ZOOM = b""
    return _FRAME_ZOOM


class _File(_Base):
    async def get(self, file_id):
        data, ctype, name = await self.blocking(self.app.store.file, file_id)
        self.set_header("Cache-Control", "private, max-age=86400")
        if self.get_query_argument("download", None) or "html" not in ctype:
            self.set_header("Content-Type", ctype if not ctype.startswith("text/html") else "application/octet-stream")
            self.set_header("Content-Disposition", f'attachment; filename="{(name or file_id).replace(chr(34), "")}"')
        else:
            # a plot: scripts run, but in an origin of its own (no cookie, no page)
            self.set_header("Content-Type", "text/html; charset=utf-8")
            self.set_header("Content-Security-Policy", "sandbox allow-scripts")
            data = bytes(data) + _frame_zoom()
        self.finish(data)


class ScilogApp:
    """The server, on its own thread and event loop."""

    def __init__(self, port=DEFAULT_PORT, host="127.0.0.1", store=None, token=None):
        self.port, self.host = port, host
        self.token = token or logs_scilog.server_key()
        self.store = store or Store()
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="scilog-viewer")
        self._thread = self._loop = self._server = self._error = None
        self._ready = threading.Event()

    def make_app(self):
        return tornado.web.Application(
            [
                (r"/", _Index),
                (r"/static/(.*)", _Static, {"path": STATIC_DIR}),
                (r"/api/alive", _Alive),
                (r"/api/me", _Me),
                (r"/api/token", _Token),
                (r"/api/token/set", _TokenSet),
                (r"/api/token/forget", _TokenForget),
                (r"/api/access", _Access),
                (r"/api/offline", _Offline),
                (r"/api/offline/keep", _OfflineKeep),
                (r"/api/logbooks", _Logbooks),
                (r"/api/posts", _Posts),
                (r"/api/edit/([0-9a-f]{24})", _Edit),
                (r"/api/upload", _Upload),
                (r"/api/save", _Save),
                (r"/api/save/([0-9a-f]{24})", _Save),
                (r"/api/save-to", _SaveTo),
                (r"/api/heading/([0-9a-f]{24})", _Heading),
                (r"/api/share/([0-9a-f]{24})", _Share),
                (r"/api/delete/([0-9a-f]{24})", _Delete),
                (r"/api/tasks", _Tasks),
                (r"/api/task", _TaskWrite),
                (r"/api/task/([0-9a-f]{24})", _TaskWrite),
                (r"/api/task/([0-9a-f]{24})/(delete|move)", _TaskWrite),
                (r"/api/write-logbook", _WriteLogbook),
                (r"/api/views", _Views),
                (r"/api/prefs", _Prefs),
                (r"/api/prefs/view", _PrefsView),
                (r"/api/view/([0-9a-f]{24})", _View),
                (r"/api/view/([0-9a-f]{24})/(delete)", _View),
                (r"/api/view/new", _ViewNew),
                (r"/api/view/([0-9a-f]{24})/(access|first)", _ViewMore),
                (r"/img/([0-9a-f]{24})", _Image),
                (r"/file/([0-9a-f]{24})", _File),
            ],
            scilog_app=self,
            compress_response=True,
        )

    @property
    def url(self):
        return f"http://localhost:{self.port}/?token={self.token}"

    def start(self, timeout=10.0):
        """Serve on a background thread; returns once listening."""
        if self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._serve, name="scilog-viewer", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("scilog viewer server did not start")
        if self._error is not None:
            self._thread = None
            raise self._error
        return self

    def _serve(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self._loop = IOLoop.current()
        try:
            self._server = self.make_app().listen(self.port, address=self.host, max_body_size=MAX_UPLOAD + 2**20)
            if self.port == 0:  # tests: an ephemeral port
                self.port = next(iter(self._server._sockets.values())).getsockname()[1]
        except Exception as exc:
            self._error = exc
            self._ready.set()
            return
        self._ready.set()
        self._loop.start()

    def stop(self):
        loop = self._loop
        if loop is None:
            return
        loop.add_callback(lambda: (self._server.stop(), loop.stop()))
        if self._thread is not None:
            self._thread.join(5)
        self._thread = self._loop = None
        self.pool.shutdown(wait=False, cancel_futures=True)
