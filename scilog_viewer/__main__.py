"""python -m scilog_viewer [--port N] [--no-browser]: the SciLog viewer's
server, in the foreground until Ctrl-C (or, with --parent, until that
process has ended)."""

import argparse
import os
import time

from scilog_viewer import DEFAULT_PORT, TOKEN_ENV

parser = argparse.ArgumentParser(prog="python -m scilog_viewer", description="The SciLog viewer's server.")
parser.add_argument("--port", type=int, default=DEFAULT_PORT)
parser.add_argument("--no-browser", action="store_true", help="only print the address")
parser.add_argument("--parent", type=int, help="end when this process has ended")
parser.add_argument("--quiet", action="store_true", help="no request log")
parser.add_argument("--new", action="store_true",
                    help="start another viewer even if one is running (otherwise the running one is opened)")
parser.add_argument("--token", action="store_true", help="keep your SciLog token (asked without echo), then exit")
parser.add_argument("--demo", nargs="?", const="", metavar="DIR",
                    help="read a made-up logbook instead of SciLog (generated once, in DIR or in the cache): "
                         "nothing is sent to SciLog and no token is needed")
parser.add_argument("--plugin", default=os.environ.get("SCILOG_VIEWER_PLUGIN"), metavar="MODULE",
                    help="a module whose setup(client, server) adds a site's own parts, e.g. a beamline account "
                         "(also $SCILOG_VIEWER_PLUGIN)")
args = parser.parse_args()

if args.plugin:
    from scilog_viewer import load_plugin

    load_plugin(args.plugin)

if args.token:
    import getpass

    from scilog_viewer import client

    print(client.TOKEN_STEPS)
    path = client.save_token(getpass.getpass("SciLog token: "), client.TOKEN_PATH)
    print(f"kept in {path}: {client.describe(client.token(path)[0])}")
    raise SystemExit(0)

if args.quiet:
    import logging

    logging.getLogger("tornado.access").setLevel(logging.WARNING)

from scilog_viewer.server import ScilogApp, Store  # noqa: E402

store = None
if args.demo is not None:
    from scilog_viewer.demo import open_demo

    store = Store(open_demo(args.demo or None))


def viewer_on(port):
    """A viewer already listening there (its own name, asked without the key), or None."""
    import json as _json
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/alive", timeout=2) as answer:
            return _json.loads(answer.read().decode()).get("scilog_viewer") is True or None
    except Exception:
        return None


def show(url):
    if args.no_browser:
        return
    from scilog_viewer.client import can_open_browser

    if can_open_browser():
        import webbrowser

        webbrowser.open(url)


try:
    app = ScilogApp(port=args.port, store=store, token=os.environ.pop(TOKEN_ENV, None)).start()
except OSError:  # the port is taken: by a viewer, or by something else entirely
    if viewer_on(args.port) and not args.new:
        # One viewer is enough: hand it the browser rather than start a second one beside
        # it. The key is kept between starts, so the page it opens is already allowed in.
        print(f"a viewer is already running: http://localhost:{args.port}/", flush=True)
        show(f"http://localhost:{args.port}/")
        raise SystemExit(0)
    print(f"port {args.port} is in use, taking another", flush=True)
    app = ScilogApp(port=0, store=store, token=os.environ.pop(TOKEN_ENV, None)).start()
print(f"scilog viewer: {app.url}", flush=True)
show(app.url)


def parent_alive():
    if args.parent is None:
        return True
    try:
        os.kill(args.parent, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # exists, owned by someone else: cannot happen for our parent, keep going
    return True


try:
    while parent_alive():
        time.sleep(2)
except KeyboardInterrupt:
    pass
finally:
    app.stop()
