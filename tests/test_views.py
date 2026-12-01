"""SciLog's views in the page itself, in a DOM (tests/test_views.mjs): applied from the menu or the
dialog, the choice kept in SciLog. node and jsdom run it; without them it is skipped."""
import os
import pathlib
import shutil
import subprocess

import pytest

HERE = pathlib.Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the page")
def test_scilog_views_are_applied_kept_in_scilog_and_say_who_reads_them():
    env = dict(os.environ)
    here = subprocess.run(["node", "-e", "require.resolve('jsdom')"], capture_output=True, text=True, cwd=HERE, env=env)
    if here.returncode:
        pytest.skip("jsdom is needed for this one: npm install jsdom (or NODE_PATH to one)")
    run = subprocess.run(["node", str(HERE / "test_views.mjs")], capture_output=True, text=True, cwd=HERE, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
