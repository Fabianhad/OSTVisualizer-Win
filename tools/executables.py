"""Absolute paths of the external programs that scripts and tests start."""

import ctypes
import shutil
from functools import cache
from pathlib import Path

_SYSTEM_DIRECTORY_BUFFER_LENGTH = 32767
_POWERSHELL_RELATIVE_PATH = ("WindowsPowerShell", "v1.0", "powershell.exe")


def _program_not_found(name: str) -> FileNotFoundError:
    return FileNotFoundError(f"{name} was not found on PATH")


def _system_directory() -> Path:
    buffer = ctypes.create_unicode_buffer(_SYSTEM_DIRECTORY_BUFFER_LENGTH)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if length == 0:
        raise ctypes.WinError()
    return Path(buffer.value)


@cache
def git_executable() -> str:
    path = shutil.which("git")
    if path is None:
        msg = "git"
        raise _program_not_found(msg)
    return path


def powershell_executable() -> str:
    return str(_system_directory().joinpath(*_POWERSHELL_RELATIVE_PATH))


@cache
def wix_executable() -> str:
    path = shutil.which("wix")
    if path is None:
        msg = "wix"
        raise _program_not_found(msg)
    return path
