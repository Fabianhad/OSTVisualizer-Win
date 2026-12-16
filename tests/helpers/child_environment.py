"""The environment of a child process that a test starts.

The app keeps its settings, license cache, log and AI token under Path.home(),
so a child that inherits the developer's USERPROFILE reads, and can write, the
real files. Every test that starts a process passes
env=isolated_child_environment(...) instead (enforced by
tests/architecture/test_child_process_isolation.py): the profile variables point
into a temporary folder of the child's own, and no other variable points into
the real profile except the repository, the Python installation and the temp
folder.
"""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

from win32com.shell import shell, shellcon

from tests.paths import REPO_ROOT

PROFILE_VARIABLES = (
    "USERPROFILE",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
)
_STRIP = " \t\"'"


def real_profile() -> Path:
    """The signed-in user's profile folder, whatever USERPROFILE says."""

    return Path(shell.SHGetKnownFolderPath(shellcon.FOLDERID_Profile, 0, None))


def _normalized(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _allowed_roots() -> tuple[str, ...]:
    roots = (
        REPO_ROOT,
        sys.prefix,
        sys.base_prefix,
        sys.exec_prefix,
        tempfile.gettempdir(),
    )
    return tuple({_normalized(Path(root).resolve()) for root in roots})


def _is_inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def exposes_real_profile(value: str) -> bool:
    """Whether a variable's value points into the real profile.

    Each os.pathsep-separated part is checked; a part inside the repository, the
    Python installation or the temp folder does not count.
    """

    profile = re.escape(_normalized(real_profile()))
    pattern = re.compile(profile + r"(?=$|[\\/\"'\s;])")
    allowed = _allowed_roots()
    for part in value.split(os.pathsep):
        text = os.path.normcase(part.strip(_STRIP))
        if not pattern.search(text):
            continue
        candidate = _normalized(text) if text else text
        if not any(_is_inside(candidate, root) for root in allowed):
            return True
    return False


def _temporary_root(owner) -> Path:
    is_case = isinstance(owner, unittest.TestCase)
    is_class = isinstance(owner, type) and issubclass(owner, unittest.TestCase)
    if is_case or is_class:
        folder = tempfile.TemporaryDirectory(
            prefix="ostv_child_", ignore_cleanup_errors=True
        )
        if is_case:
            owner.addCleanup(folder.cleanup)
        else:
            owner.addClassCleanup(folder.cleanup)
        return Path(folder.name)
    return _inside_temp(Path(owner), "the child's root")


def _inside_temp(path: Path, label: str) -> Path:
    temp = _normalized(Path(tempfile.gettempdir()).resolve())
    if not _is_inside(_normalized(path.resolve()), temp):
        message = f"{label} {path} must be inside the temporary folder {temp}"
        raise ValueError(message)
    return path


def isolated_child_environment(
    owner, *, remove=(), profile=None, **overrides
) -> dict[str, str]:
    """An os.environ copy for a child process, with its own temporary profile.

    owner is the TestCase, or TestCase class (from setUpClass or a classmethod),
    whose cleanup removes the temporary folder, or a temporary folder the caller
    manages. profile, when given, is the home folder
    to use (it must be inside the temp folder). remove drops variables and
    overrides set them, both after the isolation; a result that points into the
    real profile is refused.
    """

    root = _temporary_root(owner)
    home = (
        root / "profile" if profile is None else _inside_temp(Path(profile), "profile")
    )
    roaming = home / "AppData" / "Roaming"
    local = home / "AppData" / "Local"
    temp = root / "temp"
    for folder in (roaming, local, temp):
        folder.mkdir(parents=True, exist_ok=True)
    environment = {}
    for name, value in os.environ.items():
        if name.upper() in PROFILE_VARIABLES:
            continue
        parts = value.split(os.pathsep)
        kept = [part for part in parts if not exposes_real_profile(part)]
        if len(kept) == len(parts):
            environment[name] = value
        elif any(kept):
            environment[name] = os.pathsep.join(kept)
    environment.update(
        USERPROFILE=str(home),
        HOME=str(home),
        HOMEDRIVE=home.drive,
        HOMEPATH=str(home)[len(home.drive) :],
        APPDATA=str(roaming),
        LOCALAPPDATA=str(local),
        TEMP=str(temp),
        TMP=str(temp),
    )
    for name in remove:
        environment.pop(name, None)
    environment.update({name: str(value) for name, value in overrides.items()})
    for name, value in environment.items():
        if exposes_real_profile(value):
            message = f"{name} points into the real profile: {value}"
            raise ValueError(message)
    return environment
