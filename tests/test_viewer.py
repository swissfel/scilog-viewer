"""scilog_viewer: posts cleaned and pointed at the local server, kept up to
date incrementally, served only with the token, plots in their own origin."""
import builtins
import datetime
import http.cookiejar
import json
import time
import urllib.error
import urllib.request

import pytest


pytest.importorskip("tornado")

from scilog_viewer import client as logs_scilog
from scilog_viewer import content
from scilog_viewer.server import ScilogApp, Store

LB = "64ee4bd60000000000000004"
HOSTILE = (
    '<h2 onclick="x()">Setup</h2><script>alert(1)</script>'
    '<p style="color:red;position:fixed;background:url(x)">a</p><a href="javascript:x()">j</a>'
    '<figure class="image image_resized" style="width:50%"><img src="" title="H1" width="600" height="300"'
    ' style="aspect-ratio:600/300;"></figure>'
    '<p><a class="fileLink" target="_blank" href="file:H2">plot.html</a> <a class="fileLink" href="file:H3">d.json</a></p>'
)
FILES = [
    {"fileHash": "H1", "fileId": "a" * 24, "fileExtension": "image/png"},
    {"fileHash": "H2", "fileId": "b" * 24, "fileExtension": "file/html"},
    {"fileHash": "H3", "fileId": "c" * 24, "fileExtension": "file/json"},
]


def _check(html):
    assert "<script" not in html and "alert" not in html and "onclick" not in html and "javascript:" not in html
    assert '<p style="color:red">a</p>' in html  # colour kept, positioning and url() dropped
    assert '<figure class="image image_resized" style="width:50%">' in html
    assert f'<img src="img/{"a" * 24}" width="600" height="300" style="aspect-ratio:600/300" loading="lazy"' in html
    assert f'<span class="plot" data-file="{"b" * 24}" data-name="plot.html">' in html
    assert f'href="file/{"c" * 24}?download=1"' in html


def test_a_post_is_cleaned_and_points_at_the_server():
    pytest.importorskip("nh3")
    _check(content.clean_post(HOSTILE, FILES))


def test_without_nh3_bleach_cleans_the_same(monkeypatch):
    pytest.importorskip("bleach")
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError(n)) if n == "nh3" else real(n, *a, **k))
    _check(content.clean_post(HOSTILE, FILES))


class _FakeReader:
    identity = "Ann Example <ann@psi.ch> (token from test)"

    def __init__(self):
        self.rows = [self.row("p1", "2026-11-01T10:00:00Z", "<h2>First</h2><p>alpha</p>"),
                     self.row("p2", "2026-11-02T10:00:00Z", "<p>beta</p>")]
        self.requests = []
        self.pieces = []   # (how many, before) of every piece read from the end

    @staticmethod
    def row(i, t, html, updated=None, deleted=False):
        return {"id": i, "createdAt": t, "updatedAt": updated or t, "createdBy": "ann@psi.ch", "updatedBy": "ann@psi.ch",
                "tags": ["ARAMIS"], "textcontent": html, "files": [], "deleted": deleted, "parentId": LB}

    def posts(self, logbook, updated_after=None, children=False):
        self.requests.append(updated_after)
        return [r for r in self.rows if not updated_after or r["updatedAt"] > updated_after]

    def newest_posts(self, logbook, n, before=None, children=False):
        self.pieces.append((n, before))
        rows = sorted(self.rows, key=lambda r: r["createdAt"])
        if before:
            rows = [r for r in rows if r["createdAt"] <= before]
        return rows[-n:]

    def logbooks(self):
        return [{"id": LB, "name": "Test log", "pgroup": "p1", "location": "x", "private": False, "touched": ""}]

    def image(self, file_id):
        return b"\x89PNG", "image/png"

    def file(self, file_id):
        return b"<html><script>1</script></html>", "text/html", "plot.html"


def test_the_store_reads_a_logbook_once_then_only_what_changed(tmp_path):
    reader = _FakeReader()
    store = Store(reader, cache_dir=tmp_path / "files")
    first = store.posts(LB)
    assert [p["id"] for p in first["posts"]] == ["p1", "p2"] and first["posts"][0]["title"] == "First"
    assert first["since"] == "2026-11-02T10:00:00Z"
    assert store.posts(LB, first["since"])["posts"] == []
    reader.rows[1] = reader.row("p2", "2026-11-02T10:00:00Z", "<p>beta, edited</p>", updated="2026-11-03T09:00:00Z")
    reader.rows.append(reader.row("p3", "2026-11-03T08:00:00Z", "<p>gamma</p>"))
    reader.rows[0] = reader.row("p1", "2026-11-01T10:00:00Z", "", updated="2026-11-03T09:30:00Z", deleted=True)
    later = store.posts(LB, first["since"])
    assert [p["id"] for p in later["posts"]] == ["p2", "p3"] and later["removed"] == ["p1"]
    assert later["posts"][0]["edited"] and "edited" in later["posts"][0]["text"]
    assert reader.requests[-1] == "2026-11-02T10:00:00Z"
    data, ctype, _ = store.image("a" * 24)
    assert data == b"\x89PNG" and oct((tmp_path / "files").stat().st_mode & 0o777) == "0o700"


def test_a_long_logbook_is_read_from_its_end_a_piece_at_a_time(tmp_path):
    reader = _FakeReader()
    reader.rows = [reader.row(f"p{i:02d}", f"2026-11-{i:02d}T10:00:00Z", f"<p>{i}</p>") for i in range(1, 11)]
    store = Store(reader, cache_dir=tmp_path / "files")

    last = store.posts(LB, newest=3)
    assert [p["id"] for p in last["posts"]] == ["p08", "p09", "p10"]
    assert last["whole"] is False and last["from"] == "2026-11-08T10:00:00Z"

    older = store.posts(LB, newest=4, before=last["from"])
    # "before" is read as "no later than", so the post it names comes again (two posts can
    # carry the same instant); the page knows it already and puts only the new ones in
    assert [p["id"] for p in older["posts"]] == ["p05", "p06", "p07", "p08"]
    assert older["whole"] is False and older["from"] == "2026-11-05T10:00:00Z"

    rest = store.posts(LB, newest=8, before=older["from"])
    assert [p["id"] for p in rest["posts"]] == ["p01", "p02", "p03", "p04", "p05"]
    assert rest["whole"] is True   # shorter than asked for: that was the logbook's beginning
    assert reader.pieces == [(3, None), (4, "2026-11-08T10:00:00Z"), (8, "2026-11-05T10:00:00Z")]
    assert reader.requests == []   # the logbook was never read whole in one go

    # held whole now: a piece asked for returns everything, and says so
    again = store.posts(LB, newest=3)
    assert [p["id"] for p in again["posts"]] == [f"p{i:02d}" for i in range(1, 11)] and again["whole"]

    # ... and what changed is still found from the newest post read, piecewise or not
    reader.rows.append(reader.row("p11", "2026-11-11T10:00:00Z", "<p>new</p>"))
    assert [p["id"] for p in store.posts(LB, again["since"])["posts"]] == ["p11"]


def test_posts_written_in_the_same_instant_do_not_stop_the_reading(tmp_path):
    """A piece ends on one of several posts carrying the same instant: asking again for
    "no later than" that instant would bring the same posts back for ever."""
    reader = _FakeReader()
    reader.rows = ([reader.row("old", "2026-11-01T10:00:00Z", "<p>older still</p>")]
                   + [reader.row(f"same{i}", "2026-11-02T10:00:00Z", f"<p>{i}</p>") for i in range(4)])
    store = Store(reader, cache_dir=tmp_path / "files")
    first = store.posts(LB, newest=2)
    assert [p["id"] for p in first["posts"]] == ["same2", "same3"] and not first["whole"]
    # the next piece ends on that same instant and holds nothing new, so a wider one is asked
    # for at once: skipping the instant would leave same0 and same1 out of the logbook for good
    second = store.posts(LB, newest=2, before=first["from"])
    assert [p["id"] for p in second["posts"]] == ["old", "same0", "same1", "same2", "same3"]
    assert second["whole"]   # a piece holds what was read for it, the two already shown included
    assert reader.pieces == [(2, None), (2, "2026-11-02T10:00:00Z"), (8, "2026-11-02T10:00:00Z")]


def test_a_piece_of_a_logbook_over_http(server):
    base = f"http://localhost:{server.port}"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.open(f"{base}/?token=sesame")
    piece = json.load(opener.open(f"{base}/api/posts?logbook={LB}&newest=1"))
    assert [p["id"] for p in piece["posts"]] == ["p2"] and piece["whole"] is False
    rest = json.load(opener.open(f"{base}/api/posts?logbook={LB}&newest=1&before={piece['from']}"))
    assert [p["id"] for p in rest["posts"]] == ["p1", "p2"]   # p2 again: the page has it and skips it
    assert rest["whole"] is True
    with pytest.raises(urllib.error.HTTPError) as err:
        opener.open(f"{base}/api/posts?logbook={LB}&newest=1&before=yesterday")
    assert err.value.code == 400


@pytest.fixture
def server(tmp_path):
    app = ScilogApp(port=0, store=Store(_FakeReader(), cache_dir=tmp_path / "files"), token="sesame").start()
    yield app
    app.stop()


def test_the_server_needs_the_token_and_sandboxes_plots(server):
    base = f"http://localhost:{server.port}"
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(f"{base}/api/logbooks")
    assert err.value.code == 403
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    assert opener.open(f"{base}/?token=sesame").status == 200  # token -> cookie
    assert json.load(opener.open(f"{base}/api/logbooks"))["logbooks"][0]["name"] == "Test log"
    posts = json.load(opener.open(f"{base}/api/posts?logbook={LB}"))
    assert len(posts["posts"]) == 2
    plot = opener.open(f"{base}/file/{'b' * 24}")
    assert plot.headers["Content-Security-Policy"] == "sandbox allow-scripts"
    body = plot.read()
    # the plot as stored, then the script that shows its pictures in the viewer's lightbox
    assert body.startswith(b"<html><script>1</script></html>") and b"scilogViewerImage" in body and body.endswith(b"</script>")
    download = opener.open(f"{base}/file/{'b' * 24}?download=1")
    assert download.headers["Content-Type"] == "application/octet-stream" and "attachment" in download.headers["Content-Disposition"]
    with pytest.raises(urllib.error.HTTPError):
        opener.open(f"{base}/api/posts?logbook=../../etc")


# -- writing -----------------------------------------------------------------------------------

import base64  # noqa: E402

from scilog_viewer.server import load_config  # noqa: E402

WIDE = ('<figure class="image image_resized"><img src="" title="H1" width="1483" height="556" '
        'style="aspect-ratio:1483/556;"></figure>')


def test_the_width_scilog_keeps_in_files_reaches_the_figure():
    files = [dict(FILES[0], style={"width": "51.2%", "height": ""})]
    html = content.clean_post(WIDE, files)
    assert '<figure class="image image_resized" style="width:51.2%">' in html


def test_editor_html_goes_back_to_what_scilog_stores():
    files = [dict(FILES[0], style={"width": "300px", "height": ""}), FILES[2]]
    edited = content.editor_html(WIDE + '<p><a class="fileLink" href="file:H3">d.json</a></p>', files)
    assert f'src="img/{"a" * 24}"' in edited and f'href="file/{"c" * 24}"' in edited
    edited = edited.replace("width:300px", "width:420px")  # resized with the mouse
    text, out = content.to_scilog(edited, {f["fileId"]: f for f in files})
    assert 'style="width:420px"' in text and 'title="H1"' in text and 'src=""' in text
    assert 'href="file:H3"' in text and 'class="fileLink"' in text
    assert out[0]["style"] == {"width": "420px", "height": ""} and out[1]["fileHash"] == "H3"
    with pytest.raises(content.Unresolved, match="still being uploaded"):
        content.to_scilog('<p><img src="data:image/png;base64,AAAA"></p>', {})
    with pytest.raises(content.Unresolved, match="not a file of this post"):
        content.to_scilog(f'<figure class="image"><img src="img/{"d" * 24}"></figure>', {})


def test_a_heading_level_changes_in_place():
    text = "<h2>A</h2><p>x</p><h3 class='c'>B</h3><h2>C</h2>"
    assert content.set_heading(text, 1, "h4") == "<h2>A</h2><p>x</p><h4 class='c'>B</h4><h2>C</h2>"
    assert content.set_heading(text, 2, "p") == "<h2>A</h2><p>x</p><h3 class='c'>B</h3><p>C</p>"
    with pytest.raises(ValueError):
        content.set_heading(text, 3, "h2")


def _token(email="ann@psi.ch", roles=("p1",)):
    payload = base64.urlsafe_b64encode(json.dumps({"email": email, "roles": list(roles)}).encode()).decode().rstrip("=")
    return f"x.{payload}.y"


class _Writer(_FakeReader):
    def __init__(self, identity="Ann <ann@psi.ch> (token from test)", roles=("p1",)):
        super().__init__()
        self.identity, self.token = identity, _token(roles=roles)
        self.written = []
        self.rows[0]["updateACL"] = ["p1"]
        self.rows[1]["createdBy"], self.rows[1]["updateACL"] = "bob@psi.ch", ["p2"]

    def logbook(self, logbook_id):
        return {"ownerGroup": "p1", "accessGroups": ["p1", "unx-x"]}

    def upload_file(self, data, filename, content_type, fields):
        self.written.append(("upload", filename, fields))
        return {"id": "e" * 24, "accessHash": "hash"}

    def create_post(self, payload):
        self.written.append(("create", payload))
        row = self.row("p9", "2026-11-04T10:00:00Z", payload["textcontent"])
        row.update(files=payload["files"], tags=payload["tags"], updateACL=["p1"])
        self.rows.append(row)
        return row

    def update_post(self, post_id, payload):
        self.written.append(("update", post_id, payload))

    def post(self, post_id):
        return next(r for r in self.rows if r["id"] == post_id)


def test_writing_goes_only_where_it_is_allowed(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Writer()
    store = Store(reader, cache_dir=tmp_path / "f", config={"write_logbooks": [LB]})
    posts = {p["id"]: p for p in store.posts(LB)["posts"]}
    assert posts["p1"]["can_edit"] and not posts["p2"]["can_edit"]  # p2: bob's, another group

    up = store.upload(LB, None, "shot.png", b"\x89PNG", "image/png")
    assert up == {"fileId": "e" * 24, "url": f"img/{'e' * 24}", "name": "shot.png", "image": True}
    assert reader.written[-1][2] == {"ownerGroup": "p1", "accessGroups": ["p1", "unx-x"], "fileExtension": "png"}
    new = store.save(LB, None, f'<h2>New</h2><figure class="image image_resized" style="width:300px"><img src="{up["url"]}"></figure>',
                     ["eco-test", " "])
    kind, payload = reader.written[-1]
    assert kind == "create" and payload["parentId"] == LB and payload["tags"] == ["eco-test"]
    assert payload["files"][0]["fileId"] == "e" * 24 and payload["files"][0]["style"]["width"] == "300px"
    assert new["id"] == "p9" and new["title"] == "New"

    with pytest.raises(PermissionError, match="only your own"):
        store.save(LB, "p2", "<p>not mine</p>", [])
    store.save(LB, "p1", "<p>mine, edited</p>", ["t"], expected_updated="2026-11-01T10:00:00Z")
    assert reader.written[-1][:2] == ("update", "p1")
    with pytest.raises(RuntimeError, match="changed meanwhile"):
        store.save(LB, "p1", "<p>again</p>", [], expected_updated="2020-01-01T00:00:00Z")

    other = Store(_Writer(), cache_dir=tmp_path / "g", config={"write_logbooks": ["f" * 24]})
    with pytest.raises(PermissionError, match="not switched on"):
        other.save(LB, None, "<p>x</p>", [])
    beamline = Store(_Writer(identity="the beamline account beamline@example.org"), cache_dir=tmp_path / "h",
                     config={"write_logbooks": "all"})
    # as the beamline account too (decided 2026-11-10): the page labels it; SciLog decides as for anyone
    beamline.save(LB, None, "<p>x</p>", [])
    assert beamline.me()["as_beamline"]
    assert load_config(tmp_path / "missing.json")["write_logbooks"] == []


def test_a_write_needs_the_page_s_own_header(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    app = ScilogApp(port=0, store=Store(_Writer(), cache_dir=tmp_path / "f", config={"write_logbooks": "all"}), token="sesame").start()
    try:
        base = f"http://localhost:{app.port}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        opener.open(f"{base}/?token=sesame")
        body = json.dumps({"logbook": LB, "html": "<p>hello</p>", "tags": []}).encode()
        with pytest.raises(urllib.error.HTTPError) as err:
            opener.open(urllib.request.Request(f"{base}/api/save", data=body, method="POST"))
        assert err.value.code == 403
        req = urllib.request.Request(f"{base}/api/save", data=body, method="POST",
                                     headers={"X-Eco-Scilog": "1", "Content-Type": "application/json"})
        assert json.load(opener.open(req))["id"] == "p9"
        evil = urllib.request.Request(f"{base}/api/save", data=body, method="POST",
                                      headers={"X-Eco-Scilog": "1", "Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as err:
            opener.open(evil)
        assert err.value.code == 403
    finally:
        app.stop()


def test_writing_is_switched_on_per_logbook_and_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    cfg_path = tmp_path / "scilog_app.json"
    cfg_path.write_text(json.dumps({"other": 1}))
    store = Store(_Writer(), cache_dir=tmp_path / "f", config=load_config(cfg_path))
    store.config_path = cfg_path
    lb = "a" * 24
    assert not store.may_write_to(lb)[0]
    me = store.set_write_logbook(lb)
    assert lb in me["write_logbooks"] and "roles" not in me and store.may_write_to(lb)[0]
    saved = json.loads(cfg_path.read_text())
    assert saved["other"] == 1 and lb in saved["write_logbooks"]  # other settings kept
    assert (cfg_path.stat().st_mode & 0o777) == 0o600
    store.set_write_logbook(lb, on=False)
    assert not store.may_write_to(lb)[0]
    with pytest.raises(ValueError):
        store.set_write_logbook("../etc")
    beamline = Store(_Writer(identity="the beamline account x@psi.ch"), cache_dir=tmp_path / "h", config={"write_logbooks": []})
    beamline.set_write_logbook(lb)
    assert beamline.may_write_to(lb)[0]


def _view(i, name, others, parent=LB, title="Logbook view"):
    return {"id": i, "snippetType": "view", "name": name, "parentId": parent, "ownerGroup": "p10001", "deleted": False,
            "configuration": {"isTemplate": False, "widgetConfig": [
                {"cols": 4, "rows": 4, "x": 1, "y": 0, "config": {"general": {"type": "logbook", "title": title},
                 "filter": {"targetId": parent, "additionalLogbooks": others, "tags": [], "excludeTags": []},
                 "view": {"order": ["defaultOrder ASC"]}}},
                {"cols": 1, "rows": 4, "x": 0, "y": 0, "config": {"general": {"type": "tasks", "title": "Beamline tasks"},
                 "filter": {"snippetType": ["task"]}, "view": {}}}]}}


class _ViewReader(_Writer):
    def __init__(self, views):
        super().__init__()
        self.stored = {v["id"]: v for v in views}

    def logbook(self, logbook_id):
        return {"ownerGroup": "p1", "accessGroups": ["p1"], "location": "c" * 24}

    def logbooks(self):
        return [{"id": LB, "name": "Test log"}, {"id": "a" * 24, "name": "Run A"}, {"id": "b" * 24, "name": "Run B"}]

    def views(self, parents):
        return [v for v in self.stored.values() if v["parentId"] in parents]

    def view(self, view_id):
        return json.loads(json.dumps(self.stored[view_id]))

    def update_view(self, view_id, payload):
        self.written.append(("update_view", view_id, payload))
        self.stored[view_id].update(json.loads(json.dumps(payload)))

    def delete_view(self, view_id):
        self.written.append(("delete_view", view_id))
        del self.stored[view_id]


def test_scilog_views_are_listed_told_apart_changed_and_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    old = _view("68baa3c80000000000000001", "general", ["a" * 24])
    new = _view("68baa3ee0000000000000002", "general", ["a" * 24, "b" * 24, "b" * 24, "d" * 24])
    elsewhere = _view("68baa3ee0000000000000003", "other", [], parent="e" * 24)
    reader = _ViewReader([old, new, elsewhere])
    store = Store(reader, cache_dir=tmp_path / "cache" / "files", config={"write_logbooks": [LB]})

    listed = store.views(LB)
    assert [v["id"] for v in listed["views"]] == [old["id"], new["id"]] and listed["can_edit"]
    panel = listed["views"][1]["panels"][0]
    assert panel["type"] == "logbook" and panel["duplicates"] == 1  # "b" listed twice
    assert [(l["name"], l["readable"]) for l in panel["logbooks"]] == [("Run A", True), ("Run B", True), ("", False)]
    assert listed["views"][0]["created"] == 0x68baa3c8

    version = listed["views"][1]["version"]
    out = store.change_view(LB, new["id"], version, {"name": "general (2026)", "panels": [{"index": 0, "logbooks": ["a" * 24, "b" * 24], "tags": [" x ", ""]}]})
    kind, vid, payload = reader.written[-1]
    assert kind == "update_view" and payload["name"] == "general (2026)"
    w = payload["configuration"]["widgetConfig"]
    assert w[0]["config"]["filter"]["additionalLogbooks"] == ["a" * 24, "b" * 24] and w[0]["config"]["filter"]["tags"] == ["x"]
    assert w[0]["cols"] == 4 and w[1] == new["configuration"]["widgetConfig"][1]  # layout and the other panel kept
    assert out["name"] == "general (2026)" and out["version"] != version
    backups = list((tmp_path / "cache" / "scilog_view_backups").glob(f"{new['id']}-*.json"))
    assert backups and json.loads(backups[0].read_text())["name"] == "general"
    assert (backups[0].stat().st_mode & 0o777) == 0o600

    with pytest.raises(RuntimeError, match="changed meanwhile"):
        store.change_view(LB, new["id"], version, {"name": "again"})
    with pytest.raises(PermissionError, match="does not belong"):
        store.change_view(LB, elsewhere["id"], None, {"name": "x"})
    with pytest.raises(ValueError):
        store.change_view(LB, old["id"], None, {"panels": [{"index": 0, "logbooks": ["../x"]}]})
    with pytest.raises(ValueError, match="nothing to change"):
        store.change_view(LB, old["id"], None, {})

    assert store.remove_view(LB, old["id"], store.views(LB)["views"][0]["version"]) == {"deleted": old["id"], "name": "general"}
    assert old["id"] not in reader.stored

    readonly = Store(_ViewReader([_view("68baa3c80000000000000001", "general", [])]), cache_dir=tmp_path / "g",
                     config={"write_logbooks": []})
    assert not readonly.views(LB)["can_edit"]
    with pytest.raises(PermissionError, match="not switched on"):
        readonly.change_view(LB, "68baa3c80000000000000001", None, {"name": "x"})


class _PrefReader(_ViewReader):
    """SciLog's user-preferences as the server has them: any record, fields it does not know kept."""

    def __init__(self, views, records=()):
        super().__init__(views)
        self.records = [dict(r) for r in records]

    def me(self):
        return {"id": "u" * 24, "username": "ann"}

    def preferences(self, user_id):
        return [json.loads(json.dumps(r)) for r in self.records if r["userId"] == user_id]

    def create_preferences(self, payload):
        self.written.append(("create_prefs", payload))
        self.records.append(dict(payload, id="9" * 24))
        return self.records[-1]

    def update_preferences(self, pref_id, payload):
        self.written.append(("update_prefs", pref_id, payload))
        next(r for r in self.records if r["id"] == pref_id).update(json.loads(json.dumps(payload)))


def test_the_view_chosen_is_kept_in_scilog_and_views_say_who_reads_them(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    shared = dict(_view("68baa3c80000000000000001", "general", []), readACL=["unx-sf_bernina_bs"])
    unsaid = _view("68baa3ee0000000000000002", "mine", [])
    # writing to the logbook is off: choosing a view is no write to it
    reader = _PrefReader([shared, unsaid], records=[{"id": "8" * 24, "userId": "someone else", "scilogViewer": {"lastView": {LB: "mine"}}}])
    store = Store(reader, cache_dir=tmp_path / "c", config={"write_logbooks": []})

    views = {v["name"]: v for v in store.views(LB)["views"]}
    assert views["general"]["read"] == ["unx-sf_bernina_bs"] and views["mine"]["read"] is None

    assert store.preferences() == {"last_view": {}}   # another user's record is not ours
    choice = f"sv:{shared['id']}"
    assert store.remember_view(LB, choice) == {"last_view": {LB: choice}}
    kind, payload = reader.written[-1]
    assert kind == "create_prefs" and payload["userId"] == "u" * 24 and payload["scilogViewer"] == {"lastView": {LB: choice}}
    other = "a" * 24
    store.remember_view(other, "tag:good run")
    kind, pid, payload = reader.written[-1]
    assert kind == "update_prefs" and pid == "9" * 24
    assert payload == {"scilogViewer": {"lastView": {LB: choice, other: "tag:good run"}}}  # one logbook's choice keeps the others'
    assert store.preferences() == {"last_view": {LB: choice, other: "tag:good run"}}

    n = len(reader.written)
    store.remember_view(LB, choice)   # unchanged: nothing written
    assert len(reader.written) == n
    for bad in ["sv:../x", "tag:", "anything", None, "tag:a\nb"]:
        with pytest.raises(ValueError):
            store.remember_view(LB, bad)
    with pytest.raises(ValueError):
        store.remember_view("../x", "all")


class _AccessReader(_ViewReader):
    def logbook(self, logbook_id):
        return {"ownerGroup": "p1", "readACL": ["p1", "unx-r"], "updateACL": ["p1"], "location": "c" * 24}

    def create_view(self, payload):
        self.written.append(("create_view", payload))
        made = dict(json.loads(json.dumps(payload)), id="68baa3ff0000000000000009")
        self.stored[made["id"]] = made
        return made


def test_who_can_see_and_change_a_view_a_new_view_and_the_one_scilog_opens_first(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    old = dict(_view("68baa3c80000000000000001", "general", []), readACL=["p1", "unx-r"])
    new = dict(_view("68baa3ee0000000000000002", "mine", ["a" * 24]), readACL=["p1"])
    there = _view("68baa3ee0000000000000003", "beamline", [], parent="c" * 24)   # the location's
    reader = _AccessReader([there, new, old])
    store = Store(reader, cache_dir=tmp_path / "c", config={"write_logbooks": [LB]})

    listed = store.views(LB)
    # SciLog's order: the logbook's own oldest first (the one its page opens), the location's after
    assert [v["name"] for v in listed["views"]] == ["general", "mine", "beamline"]
    assert listed["access"] == {"me": "ann@psi.ch", "logbook_read": ["p1", "unx-r"], "logbook_edit": ["p1"], "everyone": "any-authenticated-user"}

    v = store.set_view_access(LB, new["id"], listed["views"][1]["version"], read="me")
    assert reader.written[-1] == ("update_view", new["id"], {"readACL": ["ann@psi.ch"]}) and v["read"] == ["ann@psi.ch"]
    store.set_view_access(LB, new["id"], None, read="everyone", edit="logbook")
    assert reader.written[-1][2] == {"readACL": ["any-authenticated-user", "p1", "unx-r"], "updateACL": ["p1"]}
    for bad in [{}, {"read": "all"}, {"edit": "everyone"}]:
        with pytest.raises(ValueError):
            store.set_view_access(LB, new["id"], None, **bad)

    made = store.create_view(LB, " Overnight ", from_view=new["id"], read="me")
    kind, payload = reader.written[-1]
    assert kind == "create_view" and payload["name"] == "Overnight" and payload["parentId"] == LB and payload["readACL"] == ["ann@psi.ch"]
    assert payload["configuration"]["widgetConfig"] == new["configuration"]["widgetConfig"] and made["id"] == "68baa3ff0000000000000009"
    store.create_view(LB, "Fresh")
    payload = reader.written[-1][1]
    assert "readACL" not in payload   # left to SciLog: the logbook's readers and the creator
    assert [w["config"]["general"]["type"] for w in payload["configuration"]["widgetConfig"]] == ["tasks", "logbook"]
    assert payload["configuration"]["widgetConfig"][1]["config"]["filter"]["targetId"] == LB
    with pytest.raises(ValueError):
        store.create_view(LB, "  ")

    # "mine" goes where SciLog's page opens: it and "general" trade names and panels
    mine_cfg = json.loads(json.dumps(reader.stored[new["id"]]["configuration"]))
    out = store.make_first(LB, new["id"], None)
    assert out == {"first": old["id"], "moved": new["id"]}
    assert reader.stored[old["id"]]["name"] == "mine" and reader.stored[old["id"]]["configuration"] == mine_cfg
    assert reader.stored[new["id"]]["name"] == "general"
    assert reader.stored[old["id"]]["readACL"] == ["p1", "unx-r"]   # who can see it stays with the place
    with pytest.raises(ValueError, match="already"):
        store.make_first(LB, old["id"], None)

    readonly = Store(_AccessReader([old]), cache_dir=tmp_path / "r", config={"write_logbooks": []})
    with pytest.raises(PermissionError):
        readonly.set_view_access(LB, old["id"], None, read="me")
    with pytest.raises(PermissionError):
        readonly.create_view(LB, "x")


class _Threads(_Writer):
    """Posts with SciLog's order, a comment, a reply quoting another post, and comments arriving later."""

    A, B, R = "a1" * 12, "b2" * 12, "c3" * 12

    def __init__(self):
        super().__init__()
        a = self.row(self.A, "2026-11-01T10:00:00Z", "<h1>Run</h1><p>offset fixed?</p>")
        b = self.row(self.B, "2026-11-01T12:00:00Z", "<p>later</p>")
        r = self.row(self.R, "2026-11-01T13:00:00Z", "<p>yes, fixed</p>")
        for row in (a, b, r):
            order = int(datetime.datetime.fromisoformat(row["createdAt"].replace("Z", "+00:00")).timestamp() * 1e6)
            row.update(defaultOrder=order, expiresAt="2026-11-04T10:00:00Z", updateACL=["p1"])
        a["subsnippets"] = [{"id": "d4" * 12, "parentId": self.A, "linkType": "comment", "createdAt": "2026-11-01T11:00:00Z",
                             "createdBy": "bob@psi.ch", "textcontent": "<p>looks good</p>", "files": [], "deleted": False}]
        # a reply: the copy of what it answers carries no link, only the same text (and the original's expiry)
        r["subsnippets"] = [{"id": "e5" * 12, "parentId": self.R, "linkType": "quote", "createdAt": "2026-11-01T13:00:00Z",
                             "createdBy": "ann@psi.ch", "textcontent": "<h1>Run</h1><p>offset fixed?</p>", "files": [], "deleted": False,
                             "expiresAt": "2026-11-04T10:00:00Z"}]
        self.rows = [a, b, r]
        self.kids = []

    def children_since(self, updated_after):
        return [k for k in self.kids if k["updatedAt"] > updated_after]

    def create_post(self, payload):
        row = super().create_post(payload)
        row["id"] = "f6" * 12
        row.update(createdAt="2026-11-06T08:00:00Z", updatedAt="2026-11-06T08:00:00Z", defaultOrder=payload.get("defaultOrder", 1800000000000000), expiresAt=payload.get("expiresAt"))
        return row


def test_comments_replies_and_scilogs_order_reach_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Threads()
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    first = store.posts(LB)
    a, b, r = first["posts"]
    assert [c["text"].strip() for c in a["comments"]] == ["looks good"] and a["comments"][0]["author"] == "bob@psi.ch"
    assert r["quote"]["of"] == reader.A and "offset fixed?" in r["quote"]["text"] and not b["quote"]
    assert a["t"] == a["written"] and not a["inserted"] and a["expires"] == datetime.datetime(2026, 11, 4, 10, tzinfo=datetime.timezone.utc).timestamp()

    # a comment written later does not touch its post's updatedAt; it is found all the same
    reader.kids = [{"id": "a7" * 12, "parentId": reader.B, "linkType": "comment", "createdAt": "2026-11-05T09:00:00Z",
                    "updatedAt": "2026-11-05T09:00:00Z", "createdBy": "ann@psi.ch", "textcontent": "<p>and now?</p>", "files": [], "deleted": False}]
    later = store.posts(LB, first["since"])
    assert [p["id"] for p in later["posts"]] == [reader.B] and later["posts"][0]["comments"][0]["text"].strip() == "and now?"
    assert store.posts(LB, later["since"])["posts"] == []  # seen once

    # a post inserted after A lands between A and B in SciLog's order, with the edit period asked for
    saved = store.save(LB, None, "<h2>Alignment</h2>", [], edit_days=30, after=reader.A)
    payload = reader.written[-1][1]
    assert a["order"] < payload["defaultOrder"] < b["order"]
    until = datetime.datetime.fromisoformat(payload["expiresAt"].replace("Z", "+00:00"))
    assert 29.9 < (until - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 86400 <= 30
    assert saved["inserted"] and a["t"] < saved["t"] < b["t"]
    with pytest.raises(ValueError):
        store.save(LB, None, "<p>x</p>", [], edit_days=0)
    with pytest.raises(ValueError):
        store.save(LB, None, "<p>x</p>", [], after="../x")


def test_sharing_with_everyone_logged_in_covers_files_and_comments_first(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Threads()
    a = reader.rows[0]
    a.update(readACL=["p1"], files=[{"fileId": "ab" * 12}])
    a["subsnippets"][0]["readACL"] = ["p1"]
    reader.rows[1].update(createdBy="bob@psi.ch", updateACL=["p2"])
    reader.files = {"ab" * 12: {"readACL": ["p1"]}}
    reader.file_snippet = lambda f: reader.files[f]
    reader.set_read_acl = lambda kind, i, acl: reader.written.append(("acl", kind, i, acl))
    reader.post = lambda i: json.loads(json.dumps(next(r for r in reader.rows if r["id"] == i)))
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    assert not store.posts(LB)["posts"][0]["shared"]

    out = store.share(LB, reader.A, True)
    acl = [w for w in reader.written if w[0] == "acl"]
    assert [(k, i) for _, k, i, _ in acl] == [("filesnippet", "ab" * 12), ("basesnippets", "d4" * 12), ("basesnippets", reader.A)]
    assert all("any-authenticated-user" in w[3] and "p1" in w[3] for w in acl) and out["shared"]

    # once shared, sharing again changes nothing; unsharing removes only that role
    a["readACL"] = acl[-1][3]
    reader.files["ab" * 12]["readACL"] = acl[0][3]
    n = len(reader.written)
    store.share(LB, reader.A, True)
    assert len(reader.written) == n
    out = store.share(LB, reader.A, False)
    assert [w[3] for w in reader.written[n:]] == [["p1"], ["p1"], ["p1"]] and not out["shared"]

    # someone else's post: SciLog would refuse, so does the viewer
    with pytest.raises(PermissionError):
        store.share(LB, reader.B, True)


OTHER = "0be4" * 6


class _Elsewhere(_Writer):
    """Two logbooks with different readers; posts and files as SciLog keeps them."""

    def __init__(self):
        super().__init__()
        self.read = []      # which logbooks' posts were read
        self.files = {}
        self.n = 0

    def logbook(self, logbook_id):
        return {"ownerGroup": "p1", "accessGroups": ["p1"]} if logbook_id == LB else {"readACL": ["p2", "unx-b"]}

    def posts(self, logbook, updated_after=None, children=False):
        self.read.append(logbook)
        return [r for r in self.rows if r["parentId"] == logbook and (not updated_after or r["updatedAt"] > updated_after)]

    def newest_posts(self, logbook, n, before=None, children=False):
        self.read.append(logbook)
        return [r for r in self.rows if r["parentId"] == logbook][-n:]

    def upload_file(self, data, filename, content_type, fields):
        self.files["e" * 24] = {"readACL": [fields["ownerGroup"], *fields["accessGroups"]]}
        return super().upload_file(data, filename, content_type, fields)

    def create_post(self, payload):
        self.written.append(("create", payload))
        self.n += 1
        row = self.row(f"{self.n:024x}", f"2026-11-06T08:00:0{self.n}Z", payload["textcontent"])
        row.update(parentId=payload["parentId"], files=payload["files"], tags=payload["tags"], updateACL=["p1"],
                   readACL=list(self.logbook(payload["parentId"]).get("readACL") or ["p1"]))
        self.rows.append(row)
        return row

    def post(self, post_id):
        return json.loads(json.dumps(next(r for r in self.rows if r["id"] == post_id)))

    def file_snippet(self, file_id):
        return dict(self.files[file_id])

    def set_read_acl(self, kind, i, acl):
        self.written.append(("acl", kind, i, acl))
        if kind == "filesnippet":
            self.files[i]["readACL"] = acl
        else:
            next(r for r in self.rows if r["id"] == i)["readACL"] = acl


def test_a_post_goes_to_another_logbook_with_a_copy_here_and_shared(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Elsewhere()
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB, OTHER]})
    store.posts(LB)                                   # the logbook open in the page
    store.upload(LB, None, "a.png", b"png", "image/png")
    html = f'<p>for both</p><figure class="image"><img src="img/{"e" * 24}"></figure>'

    out = store.save_to(OTHER, html, ["x"], 30, also_in=LB, share=True)
    made = [w[1] for w in reader.written if w[0] == "create"]
    assert [m["parentId"] for m in made] == [OTHER, LB]
    assert all(m["files"] and m["files"][0]["fileId"] == "e" * 24 and m["tags"] == ["x"] and m["expiresAt"] for m in made)
    acl = [w for w in reader.written if w[0] == "acl"]
    # the picture, uploaded with this logbook's groups, is made readable by the other's readers first
    assert acl[0][1:3] == ("filesnippet", "e" * 24) and {"p1", "p2", "unx-b"} <= set(acl[0][3])
    assert out["post"]["shared"] and out["copy"]["shared"] and out["post"]["id"] != out["copy"]["id"]
    assert OTHER not in reader.read                   # the other logbook is not read for it
    assert out["copy"]["id"] in store.logbooks[LB]["posts"]

    # only where writing is switched on, and nothing is posted when it is not
    n = len(reader.written)
    shut = Store(reader, cache_dir=tmp_path / "f2", config={"write_logbooks": [LB]})
    with pytest.raises(PermissionError, match="not switched on"):
        shut.save_to(OTHER, html, [], None, also_in=LB)
    assert len(reader.written) == n
    with pytest.raises(ValueError):
        store.save_to("../x", html, [])

    # to the open logbook itself, shared: one post, no copy
    out = store.save_to(LB, "<p>here</p>", [], None, also_in=LB, share=True)
    assert out["copy"] is None and out["post"]["shared"] and reader.written[-1][0] == "acl"


def test_deleting_needs_a_delete_group_and_takes_the_post_off_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Threads()
    reader.rows[0]["deleteACL"] = ["admin", "p1"]
    reader.rows[1]["deleteACL"] = ["admin"]
    reader.delete_post = lambda i: reader.written.append(("delete", i))
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    a, b, _ = store.posts(LB)["posts"]
    assert a["can_delete"] and not b["can_delete"]
    assert store.delete(LB, reader.A) == {"removed": reader.A} and reader.written[-1] == ("delete", reader.A)
    assert reader.A not in [p["id"] for p in store.posts(LB)["posts"]]
    with pytest.raises(PermissionError):
        store.delete(LB, reader.B)
    store2 = Store(reader, cache_dir=tmp_path / "files2", config={"write_logbooks": []})
    with pytest.raises(PermissionError):
        store2.delete(LB, reader.B)


class _Talk(_Threads):
    """_Threads where comments and replies are written as SciLog's own page writes them."""

    def __init__(self):
        super().__init__()
        self.n = 0
        self.rows[0]["subsnippets"][0].update(updatedAt="2026-11-01T11:00:00Z", expiresAt="2099-01-01T00:00:00Z",
                                              createdBy="ann@psi.ch", updateACL=["p1"], deleteACL=["p1"])
        self.rows[0]["deleteACL"] = ["p1"]
        self.post = lambda i: json.loads(json.dumps(self.find(i)))
        self.delete_post = lambda i: self.written.append(("delete", i))

    def find(self, i):
        for r in self.rows:
            if r["id"] == i:
                return r
            for k in r.get("subsnippets") or ():
                if k["id"] == i:
                    return k
        raise KeyError(i)

    def create_post(self, payload):
        self.written.append(("create", payload))
        self.n += 1
        t = f"2026-11-06T08:00:{self.n:02d}Z"
        row = {**payload, "id": f"{self.n:02d}" * 12, "createdAt": t, "updatedAt": t, "createdBy": "ann@psi.ch",
               "updatedBy": "ann@psi.ch", "deleted": False, "updateACL": ["p1"], "deleteACL": ["p1"]}
        if payload["linkType"] == "comment":
            self.kids.append(row)
        elif payload["linkType"] == "quote":
            self.find(payload["parentId"]).setdefault("subsnippets", []).append(row)
        else:
            row["defaultOrder"] = 1800000000000000 + self.n
            self.rows.append(row)
        return row

    def update_post(self, post_id, payload):
        self.written.append(("update", post_id, payload))
        row = self.find(post_id)
        row.update(payload, updatedAt="2026-11-07T09:00:00Z")
        if row.get("linkType") == "comment":
            self.kids.append(row)


def test_comments_and_replies_are_written_as_scilog_writes_them(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Talk()
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    a, b, _ = store.posts(LB)["posts"]
    own = a["comments"][0]
    assert own["can_edit"] and own["can_delete"] and own["expires"] > 0

    # a comment: a paragraph under the post, with the edit period; the post comes back with it
    post = store.save(LB, None, "<p>noted</p>", ["ARAMIS"], edit_days=10, comment_on=reader.B)
    payload = reader.written[-1][1]
    assert payload["linkType"] == "comment" and payload["parentId"] == reader.B and "defaultOrder" not in payload
    assert "expiresAt" in payload and post["id"] == reader.B and [c["text"].strip() for c in post["comments"]] == ["noted"]

    # a reply: a new post at the end, then a copy of the post it answers, attached as its quote
    reply = store.save(LB, None, "<p>yes</p>", [], reply_to=reader.A)
    (_, top), (_, quote) = reader.written[-2:]
    assert top["linkType"] == "paragraph" and top["parentId"] == LB
    assert quote["linkType"] == "quote" and quote["parentId"] == reply["id"] and "offset fixed?" in quote["textcontent"]
    assert quote["expiresAt"] == "2026-11-04T10:00:00Z" and "id" not in quote and "createdBy" not in quote
    assert reply["quote"]["of"] == reader.A

    # one's own comment: edited in place, deleted (its post shown without it)
    edited = store.save(LB, own["id"], "<p>looks very good</p>", ["ARAMIS"])
    assert reader.written[-1][:2] == ("update", own["id"]) and edited["id"] == reader.A
    assert [c["text"].strip() for c in edited["comments"]] == ["looks very good"]
    assert store.for_editor(LB, own["id"])["html"]
    out = store.delete(LB, own["id"])
    assert reader.written[-1] == ("delete", own["id"]) and out["post"]["comments"] == []
    with pytest.raises(ValueError):
        store.save(LB, None, "<p>x</p>", [], comment_on="../x")


class _Tasks(_Writer):
    """A logbook's tasks, as SciLog keeps them."""

    def __init__(self):
        super().__init__()
        self.task_rows = []
        for n, (text, order) in enumerate([("align the KB", 100), ("check the timing", 101), ("pump laser", 5000000)]):
            self.task_rows.append({"id": f"{n + 1:02d}" * 12, "parentId": LB, "content": text, "isDone": False, "defaultOrder": order,
                                   "createdAt": f"2026-11-0{n + 1}T10:00:00Z", "createdBy": "ann@psi.ch" if n < 2 else "bob@psi.ch",
                                   "updateACL": ["p1"] if n < 2 else ["p1", "p2"], "deleteACL": ["p1"] if n < 2 else ["p2"], "deleted": False})

    def tasks(self, logbook_id):
        return [dict(r) for r in self.task_rows if r["parentId"] == logbook_id and not r["deleted"]]

    def create_task(self, payload):
        self.written.append(("create_task", payload))
        row = {**payload, "id": f"{len(self.task_rows) + 1:02d}" * 12, "createdAt": "2026-11-09T10:00:00Z", "createdBy": "ann@psi.ch",
               "updateACL": ["p1"], "deleteACL": ["p1"], "deleted": False}
        row.setdefault("defaultOrder", 9_000_000_000_000_000)
        self.task_rows.append(row)
        return row

    def update_task(self, task_id, payload):
        self.written.append(("update_task", task_id, payload))
        next(r for r in self.task_rows if r["id"] == task_id).update(payload)

    def delete_task(self, task_id):
        self.written.append(("delete_task", task_id))
        next(r for r in self.task_rows if r["id"] == task_id)["deleted"] = True


def test_tasks_are_added_changed_reordered_and_deleted_in_scilog(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Tasks()
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    names = lambda out: [t["text"] for t in out["tasks"]]
    first = store.tasks(LB)
    assert names(first) == ["align the KB", "check the timing", "pump laser"]
    assert first["tasks"][0]["can_edit"] and first["tasks"][2]["can_edit"] and not first["tasks"][2]["can_delete"]

    # added as SciLog's page adds them (with the logbook's groups), at the end or at the top
    out = store.add_task(LB, "  new detector  ")
    payload = reader.written[-1][1]
    assert payload["snippetType"] == "task" and payload["parentId"] == LB and payload["ownerGroup"] == "p1" and not payload["isDone"]
    assert names(out)[-1] == "new detector"
    assert names(store.add_task(LB, "urgent", first=True))[0] == "urgent"
    with pytest.raises(ValueError):
        store.add_task(LB, "   ")

    # changed at any time: text, done
    one = first["tasks"][0]["id"]
    out = store.update_task(LB, one, text="align the KB mirrors", done=True)
    assert reader.written[-1] == ("update_task", one, {"content": "align the KB mirrors", "isDone": True})
    assert [t for t in out["tasks"] if t["id"] == one][0]["done"]

    # moved: between two neighbours; with no room between 100 and 101 the list is spread out first
    two, three = first["tasks"][1]["id"], first["tasks"][2]["id"]
    out = store.move_task(LB, three, before=two)
    order = names(out)
    assert order.index("pump laser") == order.index("check the timing") - 1
    out = store.move_task(LB, one, after=three)
    order = names(out)
    assert order.index("align the KB mirrors") == order.index("pump laser") + 1
    assert len({t["order"] for t in out["tasks"]}) == len(out["tasks"])  # all distinct after spreading

    # a task of another group: not changed, not deleted; one changeable by the group is not deleted by others
    with pytest.raises(PermissionError):
        store.delete_task(LB, three)
    reader.task_rows.append({"id": "0a" * 12, "parentId": LB, "content": "theirs", "isDone": False, "defaultOrder": 7_000_000_000_000_000,
                             "createdAt": "2026-11-08T10:00:00Z", "createdBy": "carl@psi.ch", "updateACL": ["p3"], "deleteACL": ["p3"],
                             "deleted": False})
    with pytest.raises(PermissionError):
        store.update_task(LB, "0a" * 12, done=True)
    with pytest.raises(PermissionError):
        store.move_task(LB, "0a" * 12, before=two)
    out = store.delete_task(LB, one)
    assert reader.written[-1] == ("delete_task", one) and "align the KB mirrors" not in names(out)
    # writing off for this logbook: nothing goes to SciLog
    store2 = Store(reader, cache_dir=tmp_path / "f2", config={"write_logbooks": []})
    with pytest.raises(PermissionError):
        store2.add_task(LB, "x")


def test_on_a_shared_account_the_access_is_chosen_and_a_personal_token_only_lent(tmp_path, monkeypatch):
    from scilog_viewer import server as srv

    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: "shared-account")
    monkeypatch.setattr("scilog_viewer.client.functional_available", lambda: True)
    monkeypatch.setattr("scilog_viewer.client.token", lambda path=None: ("x.y.z", "~/.eco/scilog_token"))  # never offered here
    beamline = _Writer(identity="the beamline account beamline@example.org", roles=("p10003",))
    asked = []
    monkeypatch.setattr("scilog_viewer.client.reader", lambda timeout=30, personal=True: asked.append(personal) or beamline)
    monkeypatch.setattr("scilog_viewer.client.save_token", lambda value, path=None: pytest.fail("a token was stored on a shared account"))

    class Probe(_Writer):
        def __init__(self, value, timeout=30):
            super().__init__(identity="?")
            self.token = value

        def get(self, path, filt=None):
            return []

    monkeypatch.setattr("scilog_viewer.client.Reader", Probe)
    store = Store(None, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})

    # nothing is read before a choice; the stored personal token is not offered on a shared account
    status = store.token_status()
    assert not status["ok"] and status["must_choose"] and asked == []
    assert status["options"]["beamline"]["available"] and not status["options"]["stored"]["available"]
    with pytest.raises(ValueError):
        store.choose_access("stored")

    # the beamline account: it may write, and the page is told it is the beamline account
    status = store.choose_access("beamline")
    assert status["ok"] and status["access"] == "beamline" and asked == [False]
    me = store.me()
    assert me["writes"] and me["as_beamline"] and store.may_write_to(LB)[0]

    # a personal token: held in this process only, for at most 8 hours
    claims = base64.urlsafe_b64encode(json.dumps({"name": "Ann", "email": "ann@psi.ch", "roles": ["p1"],
                                                  "exp": time.time() + 14 * 86400}).encode()).decode().rstrip("=")
    status = store.set_token(f"x.{claims}.y", keep=True)  # keep is ignored on a shared account
    assert status["access"] == "temporary" and status["personal"]
    assert time.time() + 7.9 * 3600 < status["expires"] <= time.time() + 8 * 3600 + 1
    assert "temporary" in store.me()["identity"] and not store.me()["as_beamline"]

    # 8 hours later it is forgotten and the choice comes again
    later = time.time() + 8 * 3600 + 5
    monkeypatch.setattr(srv.time, "time", lambda: later)
    status = store.token_status()
    assert not status["ok"] and status["must_choose"] and "forgotten" in status["why"] and store._temporary is None


def test_the_token_is_checked_with_scilog_before_it_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    reader = _Writer()
    store = Store(reader, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    store.logbooks["x"] = {}
    status = store.token_status()
    assert status["ok"] and status["personal"] and status["can_set"]

    def claim(**c):
        body = base64.urlsafe_b64encode(json.dumps(c).encode()).decode().rstrip("=")
        return f"x.{body}.y"

    with pytest.raises(ValueError, match="not a SciLog token"):
        store.set_token("nonsense")
    with pytest.raises(ValueError, match="expired"):
        store.set_token(claim(exp=1))
    kept, probed = [], []

    class Probe:
        def __init__(self, value, timeout=30):
            self.value = value

        def get(self, path, filt=None):
            probed.append(self.value)
            if self.value.endswith("refused"):
                raise logs_scilog.TokenError("SciLog refused the token")

    monkeypatch.setattr("scilog_viewer.client.Reader", Probe)
    monkeypatch.setattr("scilog_viewer.client.save_token", lambda v, path=None: kept.append(v))
    with pytest.raises(logs_scilog.TokenError):
        store.set_token(claim(exp=4102444800)[:-1] + "refused")
    assert kept == []  # refused by SciLog: not kept
    good = claim(exp=4102444800, email="ann@psi.ch")
    monkeypatch.setattr(Store, "token_status", lambda self: {"ok": True})
    store.set_token(" Bearer " + good + "\n")
    assert kept == [good] and probed[-1] == good and store.logbooks == {} and store._reader is None


def test_a_refused_page_says_why(server):
    def refused(url, host=None):
        req = urllib.request.Request(url, headers={"Host": host} if host else {})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=10)
        assert err.value.code == 403
        return err.value.read().decode()

    base = f"http://localhost:{server.port}"
    # an address from an earlier start (another key), or none at all: what to open instead
    for url in (f"{base}/?token=old-key", f"{base}/"):
        page = refused(url)
        assert "earlier start" in page and "this time" in page and "sesame" not in page
    # asked for by the machine's name: only localhost, and how to forward the port
    page = refused(f"http://127.0.0.1:{server.port}/?token=sesame", host=f"saresb-cons-05:{server.port}")
    assert "saresb-cons-05" in page and f"ssh -L {server.port}:localhost:{server.port}" in page
    # the API says it in a sentence too
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(f"{base}/api/logbooks", timeout=10)
    assert "printed" in json.loads(err.value.read())["error"]


def test_pages_asked_for_under_another_name_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    app = ScilogApp(port=0, store=Store(_Writer(), cache_dir=tmp_path / "files", config={}), token="sesame").start()
    try:
        for host, code in (("localhost", 200), ("127.0.0.1", 200), ("evil.example", 403)):
            req = urllib.request.Request(f"http://127.0.0.1:{app.port}/api/token?token=sesame", headers={"Host": f"{host}:{app.port}"})
            try:
                got = urllib.request.urlopen(req, timeout=10).status
            except urllib.error.HTTPError as e:
                got = e.code
            assert got == code, host
    finally:
        app.stop()


def test_a_plugin_provides_the_beamline_account(tmp_path, monkeypatch):
    """load_plugin: a site's module adds a beamline account and its settings; SciLog is then read as that
    account on a shared account, and its token is asked for again after SciLog refused it."""
    import sys

    from scilog_viewer import client, load_plugin, server

    (tmp_path / "site_plugin.py").write_text(
        "def setup(client, server):\n"
        "    client.FUNCTIONAL_USER = 'beamline@example.org'\n"
        "    client.SHARED_ACCOUNTS = ('shared-account',)\n"
        "    calls = []\n"
        "    def functional_login(url, session=None, timeout=30):\n"
        "        calls.append(url)\n"
        "        return 'h.' + __import__('base64').urlsafe_b64encode(b'{\"exp\": 9999999999}').decode().rstrip('=') + '.s'\n"
        "    functional_login.calls = calls\n"
        "    client.functional_login = functional_login\n"
        "    server.DEFAULT_WRITE_LOGBOOKS = ['a' * 24]\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("FUNCTIONAL_USER", "SHARED_ACCOUNTS", "functional_login"):
        monkeypatch.setattr(client, name, getattr(client, name))
    monkeypatch.setattr(server, "DEFAULT_WRITE_LOGBOOKS", server.DEFAULT_WRITE_LOGBOOKS)
    monkeypatch.setattr(client, "_functional", {})
    assert not client.functional_available()
    load_plugin("site_plugin")
    sys.modules.pop("site_plugin")
    assert client.functional_available()
    assert server.load_config(tmp_path / "missing.json")["write_logbooks"] == ["a" * 24]
    monkeypatch.setattr("getpass.getuser", lambda: "shared-account")
    r = client.reader()
    assert r.identity == "the beamline account beamline@example.org"
    client.reader()
    assert len(client.functional_login.calls) == 1  # kept until it expires
    client._functional.clear()  # what a refused token does
    client.reader()
    assert len(client.functional_login.calls) == 2


# -- a viewer that was closed, and one that is started twice -----------------------------------


def test_alive_is_answered_without_the_key_and_says_nothing_else(server):
    """How a second start, and a page whose server went away, recognise a viewer."""
    answer = json.load(urllib.request.urlopen(f"http://localhost:{server.port}/api/alive"))
    assert answer == {"scilog_viewer": True, "port": server.port}
    with pytest.raises(urllib.error.HTTPError) as err:          # everything else still needs the key
        urllib.request.urlopen(f"http://localhost:{server.port}/api/me")
    assert err.value.code == 403


def test_the_key_is_kept_so_a_page_left_open_is_let_back_in(tmp_path, monkeypatch):
    """The page's cookie outlives the program: a restart used to turn it away with a 403."""
    monkeypatch.setenv("SCILOG_VIEWER_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(logs_scilog, "KEY_PATH", tmp_path / "config" / "key")
    first = logs_scilog.server_key()
    assert len(first) >= 20
    assert logs_scilog.server_key() == first                          # the same at the next start
    assert (tmp_path / "config" / "key").stat().st_mode & 0o077 == 0  # and nobody else's to read

    was = ScilogApp(port=0, store=Store(_FakeReader(), cache_dir=tmp_path / "f")).start()
    key, port = was.token, was.port
    was.stop()
    again = ScilogApp(port=0, store=Store(_FakeReader(), cache_dir=tmp_path / "f")).start()
    try:
        assert again.token == key                                # the cookie of the open page still fits
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        opener.addheaders = [("Cookie", f"scilog_viewer_token={key}")]
        assert opener.open(f"http://localhost:{again.port}/api/logbooks").status == 200
    finally:
        again.stop()


# -- logbooks kept on this computer ------------------------------------------------------------


class _Unplugged(_FakeReader):
    """SciLog as it is on a train: nothing answers."""

    def __init__(self):
        super().__init__()
        self.away = False

    def _check(self):
        if self.away:
            import requests.exceptions

            raise requests.exceptions.ConnectionError("no route to scilog.psi.ch")

    def posts(self, *a, **k):
        self._check()
        return super().posts(*a, **k)

    def newest_posts(self, *a, **k):
        self._check()
        return super().newest_posts(*a, **k)

    def logbooks(self):
        self._check()
        return super().logbooks()

    def file(self, file_id):
        self._check()
        return super().file(file_id)


def _with_copies(tmp_path, reader=None):
    store = Store(reader or _Unplugged(), cache_dir=tmp_path / "files")
    store.offline.where = tmp_path / "offline"
    return store


def test_a_kept_logbook_is_read_when_scilog_cannot_be(tmp_path):
    store = _with_copies(tmp_path)
    store._reader.rows[0]["files"] = [{"fileId": "a" * 24, "fileHash": "H1"}]

    row = store.offline.keep(LB)
    assert row["posts"] == 2 and row["files"] == 1 and row["bytes"] > 0
    assert [r["id"] for r in store.offline.rows()] == [LB]

    store._reader.away = True                       # the network goes
    store.logbooks.clear()                          # and the viewer is started again
    answer = store.posts(LB)
    assert [p["id"] for p in answer["posts"]] == ["p1", "p2"]
    assert answer["offline"] is True and answer["whole"] is True
    assert [b["name"] for b in store.list_logbooks()] == ["Test log"]
    assert store.list_logbooks()[0]["offline"] is True
    assert store.image("a" * 24)[0] == b"<html><script>1</script></html>"   # out of the file cache


def test_without_a_copy_a_dead_network_is_still_an_error(tmp_path):
    store = _with_copies(tmp_path)
    store._reader.away = True
    with pytest.raises(Exception) as err:
        store.posts(LB)
    assert "no route" in str(err.value)


def test_a_copy_is_dropped_with_the_files_no_other_copy_wants(tmp_path):
    store = _with_copies(tmp_path)
    store._reader.rows[0]["files"] = [{"fileId": "a" * 24, "fileHash": "H1"}]
    store.offline.keep(LB)
    assert (tmp_path / "files" / ("a" * 24)).exists()
    store.offline.drop(LB)
    assert store.offline.rows() == []
    assert not (tmp_path / "files" / ("a" * 24)).exists()
    store._reader.away = True
    with pytest.raises(Exception):
        store.posts(LB)                              # nothing kept: nothing to fall back on


def test_only_the_text_can_be_kept(tmp_path):
    store = _with_copies(tmp_path)
    store._reader.rows[0]["files"] = [{"fileId": "a" * 24, "fileHash": "H1"}]
    row = store.offline.keep(LB, with_files=False)
    assert row["files"] == 0 and row["with_files"] is False
    assert not (tmp_path / "files" / ("a" * 24)).exists()


def test_a_failure_that_is_not_a_missing_network_stays_a_failure(tmp_path):
    """A logbook SciLog refuses must not be answered with yesterday's copy."""
    from scilog_viewer import offline

    assert offline.unreachable(ConnectionResetError("reset")) is True
    assert offline.unreachable(ValueError("not a logbook id")) is False
    assert offline.unreachable(KeyError("no post")) is False


def test_the_page_can_keep_a_logbook_and_follow_it(tmp_path):
    """/api/offline and /api/offline/keep, as the panel uses them."""
    store = Store(_FakeReader(), cache_dir=tmp_path / "files")
    store.offline.where = tmp_path / "offline"
    app = ScilogApp(port=0, store=store, token="sesame").start()
    try:
        base = f"http://localhost:{app.port}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        opener.open(f"{base}/?token=sesame")
        before = json.load(opener.open(f"{base}/api/offline"))
        assert before["rows"] == [] and before["reachable"] is True and before["free"] > 0

        ask = urllib.request.Request(f"{base}/api/offline/keep", method="POST",
                                     data=json.dumps({"keep": [LB], "files": True}).encode(),
                                     headers={"Content-Type": "application/json", "X-Eco-Scilog": "1"})
        assert json.load(opener.open(ask))["ok"] is True
        for _ in range(100):
            state = json.load(opener.open(f"{base}/api/offline"))
            if state["job"] and state["job"]["ended"]:
                break
            time.sleep(0.05)
        assert state["job"]["error"] == ""
        assert [r["id"] for r in state["rows"]] == [LB]
        assert state["rows"][0]["posts"] == 2

        gone = urllib.request.Request(f"{base}/api/offline/keep", method="POST",
                                      data=json.dumps({"keep": []}).encode(),
                                      headers={"Content-Type": "application/json", "X-Eco-Scilog": "1"})
        opener.open(gone)
        assert json.load(opener.open(f"{base}/api/offline"))["rows"] == []
    finally:
        app.stop()


def test_log_out_forgets_the_personal_token_and_the_beamline_account_follows(tmp_path, monkeypatch):
    from scilog_viewer import client

    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: None)
    monkeypatch.delenv("SCILOG_TOKEN", raising=False)
    monkeypatch.delenv("ECO_SCILOG_TOKEN", raising=False)
    own, eco = tmp_path / "token", tmp_path / "eco_token"
    own.write_text("a.b.c\n")
    eco.write_text("a.b.c\n")
    monkeypatch.setattr(client, "TOKEN_PATH", own)
    monkeypatch.setattr(client, "ECO_TOKEN_PATH", eco)
    beamline = _Writer(identity="the beamline account beamline@example.org")
    monkeypatch.setattr("scilog_viewer.client.functional_available", lambda: True)
    monkeypatch.setattr("scilog_viewer.client.reader", lambda timeout=30, personal=True: beamline)
    store = Store(None, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    store.access = "stored"
    status = store.forget_token()
    assert not own.exists() and not eco.exists()  # both places a kept token is read from
    assert status["ok"] and status["access"] == "beamline" and not status["personal"]

    # without a readable beamline password the page asks again
    monkeypatch.setattr("scilog_viewer.client.functional_available", lambda: False)

    def no_access(timeout=30, personal=True):
        raise client.TokenError(client.TOKEN_HELP)

    monkeypatch.setattr("scilog_viewer.client.reader", no_access)
    store.access = "stored"
    assert store.forget_token()["ok"] is False

    # a token from the environment cannot be forgotten from the page
    monkeypatch.setenv("SCILOG_TOKEN", "a.b.c")
    store.access = "stored"
    with pytest.raises(ValueError, match="SCILOG_TOKEN"):
        store.forget_token()


def test_log_out_on_a_shared_account_drops_the_lent_token_only(tmp_path, monkeypatch):
    monkeypatch.setattr("scilog_viewer.client._shared_account", lambda: "shared-account")
    monkeypatch.setattr("scilog_viewer.client.functional_available", lambda: True)
    monkeypatch.setattr("scilog_viewer.client.token", lambda path=None: pytest.fail("a kept token was looked for"))
    beamline = _Writer(identity="the beamline account beamline@example.org")
    monkeypatch.setattr("scilog_viewer.client.reader", lambda timeout=30, personal=True: beamline)
    store = Store(None, cache_dir=tmp_path / "files", config={"write_logbooks": [LB]})
    store._temporary, store.access = ("x.y.z", time.time() + 3600), "temporary"
    status = store.forget_token()
    assert store._temporary is None and status["ok"] and status["access"] == "beamline"


def test_the_log_out_endpoint_is_a_write(server):
    req = urllib.request.Request(f"http://localhost:{server.port}/api/token/forget?token=sesame", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as err:  # no X-Eco-Scilog header: refused
        urllib.request.urlopen(req, timeout=10)
    assert err.value.code == 403
