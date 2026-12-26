"""A folder that refuses new files, with a real Windows access rule."""

import contextlib
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from tests.helpers.child_environment import isolated_child_environment

_EVERYONE = "*S-1-1-0"


def _change_rules(owner, folder, *arguments):
    tool = Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
    subprocess.run(
        [tool, str(folder), *arguments],
        check=True,
        capture_output=True,
        env=isolated_child_environment(owner),
    )


@contextlib.contextmanager
def no_new_files(owner, folder):
    """Refuse new files in folder; a search for a free name ends after 50 tries."""
    _change_rules(owner, folder, "/deny", f"{_EVERYONE}:(WD)")
    try:
        with patch("tempfile.TMP_MAX", 50):
            yield
    finally:
        _change_rules(owner, folder, "/remove:d", _EVERYONE)
