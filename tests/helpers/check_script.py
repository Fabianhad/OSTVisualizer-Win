"""Runs one of the tools/check_*.py scripts as a script."""

import contextlib
import io
import runpy
import sys
from unittest.mock import patch

from tests.paths import REPO_ROOT


def script_exit_code(repo, name, *arguments):
    """The exit code of a copy of the script that takes repo as its repository."""

    path = repo / "tools" / f"{name}.py"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes((REPO_ROOT / "tools" / path.name).read_bytes())
    quiet = io.StringIO()
    with (
        patch.object(sys, "argv", [str(path), *arguments]),
        patch.object(sys, "path", list(sys.path)),
        contextlib.redirect_stdout(quiet),
        contextlib.redirect_stderr(quiet),
    ):
        try:
            runpy.run_path(str(path), run_name="__main__")
        except SystemExit as ended:
            return ended.code
    return None


def write_files(repo, files):
    for relative, text in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
