"""The outline at one place, as the editor's card shows it (tests/test_headctx.mjs). node runs it;
without it it is skipped."""
import pathlib
import shutil
import subprocess

import pytest

HERE = pathlib.Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run it")
def test_where_a_heading_lands():
    run = subprocess.run(["node", str(HERE / "test_headctx.mjs")], capture_output=True, text=True, cwd=HERE)
    assert run.returncode == 0, run.stdout + run.stderr
