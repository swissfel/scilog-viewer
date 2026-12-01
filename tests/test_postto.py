""""Post to …" in the editor, in a DOM with a stand-in for CKEditor (tests/test_postto.mjs). node and
jsdom run it; without them it is skipped."""
import os
import pathlib
import shutil
import subprocess

import pytest

HERE = pathlib.Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the page")
def test_a_post_is_sent_to_another_logbook_from_the_editor():
    env = dict(os.environ)
    here = subprocess.run(["node", "-e", "require.resolve('jsdom')"], capture_output=True, text=True, cwd=HERE, env=env)
    if here.returncode:
        pytest.skip("jsdom is needed for this one: npm install jsdom (or NODE_PATH to one)")
    run = subprocess.run(["node", str(HERE / "test_postto.mjs")], capture_output=True, text=True, cwd=HERE, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
