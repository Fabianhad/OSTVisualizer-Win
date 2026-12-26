import contextlib
import os
import shutil
import stat
from collections.abc import Iterator

from ....domain.utils.file_beside import create_file_beside


@contextlib.contextmanager
def files_replaced_on_success(*targets: str) -> Iterator[list[str]]:
    written: list[str] = []
    try:
        written.extend(create_file_beside(target, ".export-") for target in targets)
        yield written
        for path in written:
            with open(path, "r+b") as file:
                os.fsync(file.fileno())
        _replace_all(list(zip(written, targets, strict=True)))
    finally:
        for path in written:
            _discard(path)


def _replace_all(pairs: list[tuple[str, str]]) -> None:
    (written, target), *others = pairs
    if not others:
        os.replace(written, target)
        return
    old = _copy_beside(target) if os.path.exists(target) else None
    try:
        os.replace(written, target)
    except BaseException:
        _discard(old)
        raise
    try:
        _replace_all(others)
    except BaseException:
        _put_back(old, target)
        raise
    _discard(old)


def _discard(path: str | None) -> None:
    if path is not None:
        with contextlib.suppress(OSError):
            os.remove(path)


def _copy_beside(target: str) -> str:
    copy = create_file_beside(target, ".old-")
    try:
        shutil.copy2(target, copy)
        os.chmod(copy, stat.S_IREAD | stat.S_IWRITE)
    except BaseException:
        _discard(copy)
        raise
    return copy


def _put_back(old: str | None, target: str) -> None:
    if old is None:
        os.remove(target)
    else:
        os.replace(old, target)
