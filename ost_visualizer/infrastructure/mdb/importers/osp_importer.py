import hashlib
import logging
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from ....application.dtos.import_result import (
    IMPORT_FAILED_UNEXPECTEDLY,
    ImportResult,
    ImportStatus,
)
from ....application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ....domain.entities.file_extensions import OSP_IMAGE_EXTENSIONS
from ....domain.services.file_names import bid_name_for_filename
from ....presentation.visualization.exporters import ost_cab
from ....shared.texts import (
    OSP_IMPORTER_LOG_OSP_IMPORT_COULD_NOT_RESOLVE_REFERENCED,
    OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED,
    OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER,
)
from ...app_paths import get_default_working_dir
from ..xml_documents import parse_xml_file
from .ost_importer import OstImporter

_DIRECT_IMAGE_MEMBER_DEPTH = 2


logger = logging.getLogger(__name__)
_OSP_TEMP_PREFIX = "ostv_osp_"
_TEMP_NAME_RANDOM_LENGTH = 8
_WINDOWS_PATH_LIMIT = 240
_IMAGE_MEMBER_ROOT = "TempImages!.tmp"
_IMAGE_PATH_ATTRS = ("ImagePath", "OverlayImagePath")
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {
        f"{device}{suffix}"
        for device in ("COM", "LPT")
        for suffix in "123456789\u00b9\u00b2\u00b3"
    }
)


class _OspFormatError(ValueError):
    """Raised when an OSP archive violates the supported package format."""


class _TempFolderTooLongError(OSError):
    """Raised when even short names would not fit under the temporary folder."""


def _temp_folder_path_is_too_long() -> _TempFolderTooLongError:
    return _TempFolderTooLongError("the path of the temporary folder is too long")


def _image_staging_content_address_collision(dest_path_name) -> _OspFormatError:
    return _OspFormatError(
        f"image staging content-address collision for {dest_path_name!r}"
    )


def _unsafe_cab_member_path(member_name) -> _OspFormatError:
    return _OspFormatError(f"unsafe CAB member path: {member_name!r}")


def _archive_must_contain_exactly_one_top(len_ost_members) -> _OspFormatError:
    return _OspFormatError(
        "archive must contain exactly one top-level .ost file; found "
        f"{len_ost_members}",
    )


def _image_staging_name_is_a_reserved(member_name) -> _OspFormatError:
    return _OspFormatError(
        f"image staging name is a reserved device name: {member_name!r}"
    )


def _duplicate_or_conflicting_cab_member(member_name) -> _OspFormatError:
    return _OspFormatError(f"duplicate or conflicting CAB member: {member_name!r}")


def _unsupported_member_under(image_member_root, member_name) -> _OspFormatError:
    return _OspFormatError(
        f"unsupported member under {image_member_root}: {member_name!r}"
    )


def _osp_archive_could_not_be_extracted() -> _OspFormatError:
    return _OspFormatError("the OSP archive could not be extracted")


def _embedded_ost_member_was_not_extracted(ost_member_name) -> _OspFormatError:
    return _OspFormatError(f"embedded OST member was not extracted: {ost_member_name}")


def _image_member_was_not_extracted(member_name) -> _OspFormatError:
    return _OspFormatError(f"image member was not extracted: {member_name}")


def _image_staging_destination_collision_between(
    member_name, conflicting_member
) -> _OspFormatError:
    return _OspFormatError(
        "image staging destination collision between "
        f"{member_name!r}"
        " and "
        f"{conflicting_member!r}",
    )


@dataclass(frozen=True)
class _OspPackage:
    member_names: tuple[str, ...]
    ost_member_name: str
    image_members_by_path: dict[str, str]


@dataclass(frozen=True)
class _ImageReference:
    original_path: str
    member_name: str


def _cab_extract_output_dir(path: Path) -> str:
    resolved = str(path.resolve())
    if os.name != "nt":
        return resolved
    if resolved.startswith("\\\\?\\"):
        return resolved
    if resolved.startswith("\\\\"):
        return "\\\\?\\UNC\\" + resolved[2:]
    return "\\\\?\\" + resolved


def _is_safe_extract_root(root: Path, member_names: tuple[str, ...]) -> bool:
    if os.name != "nt":
        return True
    return all(
        len(str(root / member_name)) < _WINDOWS_PATH_LIMIT
        for member_name in member_names
    )


def _is_windows_device_name(part: str) -> bool:
    return part.partition(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICE_NAMES


def _ends_in_dot_or_space(part: str) -> bool:
    return part.endswith((".", " "))


def _is_safe_cab_member_name(member_name: str) -> bool:
    if not isinstance(member_name, str) or not member_name:
        return False
    member_path = PureWindowsPath(member_name.replace("/", "\\"))
    if member_path.is_absolute() or member_path.drive or member_path.root:
        return False
    parts = member_path.parts
    return bool(parts) and all(
        not _ends_in_dot_or_space(part)
        and ":" not in part
        and not _is_windows_device_name(part)
        for part in parts
    )


def _create_extract_temp_dir(file_names: tuple[str, ...]) -> Path:
    parent = Path(tempfile.gettempdir())
    longest_root = parent / (_OSP_TEMP_PREFIX + "x" * _TEMP_NAME_RANDOM_LENGTH)
    if not _is_safe_extract_root(longest_root, file_names):
        raise _temp_folder_path_is_too_long()
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=_OSP_TEMP_PREFIX, dir=str(parent)))


def _cab_member_destination(root: Path, member_name: str) -> Path:
    destination = _cab_member_path(root, member_name)
    if (
        any(_ends_in_dot_or_space(part) for part in _windows_path_parts(member_name))
        or root.resolve() not in destination.resolve().parents
    ):
        raise _unsafe_cab_member_path(member_name)
    return destination


def _create_cab_member_parent_dir(tmp_path: Path, member_name: str) -> None:
    subdir = _cab_member_destination(tmp_path, member_name).parent
    Path(_cab_extract_output_dir(subdir)).mkdir(parents=True, exist_ok=True)


def _remove_temp_tree(path: Path) -> None:
    try:
        shutil.rmtree(_cab_extract_output_dir(path))
    except FileNotFoundError:
        return
    except Exception as error:
        logger.warning(
            "Failed to remove temporary OSP extraction directory %s: %s",
            path,
            type(error).__name__,
        )


def _inspect_package(member_names: Iterable[str]) -> _OspPackage:
    normalized_names = []
    seen_names = set()
    ost_members = []
    image_members_by_path: dict[str, str] = {}
    for raw_name in member_names:
        if not _is_safe_cab_member_name(raw_name):
            raise _unsafe_cab_member_path(raw_name)
        parts = _windows_path_parts(raw_name)
        member_name = "\\".join(parts)
        member_key = member_name.casefold()
        if member_key in seen_names:
            raise _duplicate_or_conflicting_cab_member(member_name)
        seen_names.add(member_key)
        normalized_names.append(member_name)
        if len(parts) == 1 and PureWindowsPath(member_name).suffix.lower() == ".ost":
            ost_members.append(member_name)
        if parts[0].casefold() != _IMAGE_MEMBER_ROOT.casefold():
            continue
        if len(parts) < _DIRECT_IMAGE_MEMBER_DEPTH or not _is_supported_image_path(
            member_name
        ):
            raise _unsupported_member_under(_IMAGE_MEMBER_ROOT, member_name)
        image_members_by_path[member_key] = member_name
    if len(ost_members) != 1:
        raise _archive_must_contain_exactly_one_top(len(ost_members))
    return _OspPackage(
        member_names=tuple(normalized_names),
        ost_member_name=ost_members[0],
        image_members_by_path=image_members_by_path,
    )


_DAMAGED_OSP = ImportResult(
    ImportStatus.DAMAGED, OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED
)
_TEMP_FOLDER_TOO_LONG = ImportResult(
    ImportStatus.UNEXPECTED,
    OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER,
)


def _log_corrupt_embedded_ost(osp_file_path: str, error: ET.ParseError) -> None:
    logger.error(
        "Cannot import OSP %s: embedded OST data is corrupt: %s",
        osp_file_path,
        type(error).__name__,
    )


def _log_refused_osp(osp_file_path: str, error: Exception) -> None:
    logger.error("Cannot import OSP %s: %s", osp_file_path, type(error).__name__)


def _log_unexpected_failure(osp_file_path: str, error: Exception) -> None:
    logger.error(
        "Unexpected OSP import failure: %s: %s", osp_file_path, type(error).__name__
    )


class OspImporter:
    def __init__(self, ost_importer: OstImporter):
        self._ost_importer = ost_importer

    def import_osp(
        self,
        osp_file_path: str,
        target_db_path: str,
        target_project_uid: str | None = None,
    ) -> ImportResult:
        try:
            with self._extracted_ost(osp_file_path) as ost_path:
                return self._ost_importer.import_ost(
                    str(ost_path), target_db_path, target_project_uid
                )
        except DatabaseCommitError:
            raise
        except _OspFormatError as exc:
            _log_refused_osp(osp_file_path, exc)
            return _DAMAGED_OSP
        except ET.ParseError as exc:
            _log_corrupt_embedded_ost(osp_file_path, exc)
            return _DAMAGED_OSP
        except _TempFolderTooLongError as exc:
            _log_refused_osp(osp_file_path, exc)
            return _TEMP_FOLDER_TOO_LONG
        except Exception as exc:
            _log_unexpected_failure(osp_file_path, exc)
            return IMPORT_FAILED_UNEXPECTEDLY

    def import_osp_mutation(
        self,
        osp_file_path: str,
        target_db_path: str,
        target_project_uid: str | None,
        recorder,
    ) -> dict[str, object]:
        try:
            with self._extracted_ost(osp_file_path) as ost_path:
                return self._ost_importer.import_ost_mutation(
                    str(ost_path),
                    target_db_path,
                    target_project_uid,
                    recorder,
                )
        except _OspFormatError as exc:
            _log_refused_osp(osp_file_path, exc)
            raise ValueError(OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED) from exc
        except ET.ParseError as exc:
            _log_corrupt_embedded_ost(osp_file_path, exc)
            raise ValueError(OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED) from exc
        except _TempFolderTooLongError as exc:
            _log_refused_osp(osp_file_path, exc)
            raise ValueError(
                OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER
            ) from exc

    @contextmanager
    def _extracted_ost(self, osp_file_path: str):
        package = _inspect_package(ost_cab.list_cab(osp_file_path))
        used_members = (
            package.ost_member_name,
            *package.image_members_by_path.values(),
        )
        tmp_path = _create_extract_temp_dir(
            tuple(_short_member_name(name) for name in used_members)
        )
        try:
            output_dir = _cab_extract_output_dir(tmp_path)
            for name in package.member_names:
                _create_cab_member_parent_dir(Path(output_dir), name)
            if not ost_cab.extract_cab(osp_file_path, output_dir):
                raise _osp_archive_could_not_be_extracted()
            _shorten_long_member_paths(tmp_path, used_members)
            ost_path = _unpacked_member_path(tmp_path, package.ost_member_name)
            if not ost_path.is_file():
                raise _embedded_ost_member_was_not_extracted(package.ost_member_name)
            ost_stem = PureWindowsPath(package.ost_member_name).stem
            bid_name = bid_name_for_filename(ost_stem.rstrip(". "))
            dest_dir = get_default_working_dir() / bid_name
            self._extract_images(
                tmp_path,
                ost_path,
                dest_dir,
                package.image_members_by_path,
            )
            yield ost_path
        finally:
            _remove_temp_tree(tmp_path)

    def _extract_images(
        self,
        tmp_path: Path,
        ost_path: Path,
        dest_dir: Path,
        image_members_by_path: dict[str, str],
    ) -> None:
        tree = parse_xml_file(str(ost_path))
        image_refs = self._collect_image_references(
            tree.getroot(), image_members_by_path
        )
        if not image_refs:
            return
        copied_paths = self._copy_referenced_images(tmp_path, dest_dir, image_refs)
        self._rewrite_image_paths(tree, ost_path, copied_paths)

    def _collect_image_references(
        self,
        root: ET.Element,
        image_members_by_path: dict[str, str],
    ) -> list[_ImageReference]:
        image_refs_by_original: dict[str, _ImageReference] = {}
        missing_paths: dict[str, None] = {}
        for page_elem in root.iter("BidPage"):
            for attr in _IMAGE_PATH_ATTRS:
                image_path = page_elem.get(attr)
                if not image_path or not _is_supported_image_path(image_path):
                    continue
                member_name = _resolve_image_member(image_path, image_members_by_path)
                if member_name is None:
                    missing_paths[image_path] = None
                    continue
                image_refs_by_original[image_path] = _ImageReference(
                    original_path=image_path,
                    member_name=member_name,
                )
        if missing_paths:
            logger.warning(
                OSP_IMPORTER_LOG_OSP_IMPORT_COULD_NOT_RESOLVE_REFERENCED.format(
                    missing_path_count=len(missing_paths),
                )
            )
        return list(image_refs_by_original.values())

    def _copy_referenced_images(
        self,
        tmp_path: Path,
        dest_dir: Path,
        image_refs: list[_ImageReference],
    ) -> dict[str, str]:
        for image_ref in image_refs:
            source_path = _unpacked_member_path(tmp_path, image_ref.member_name)
            if not source_path.is_file():
                raise _image_member_was_not_extracted(image_ref.member_name)
        copied_paths: dict[str, str] = {}
        destinations_by_member: dict[str, str] = {}
        members_by_destination: dict[str, str] = {}
        for image_ref in image_refs:
            source_path = _unpacked_member_path(tmp_path, image_ref.member_name)
            member_key = image_ref.member_name.casefold()
            destination = destinations_by_member.get(member_key)
            if destination is None:
                dest_path = dest_dir / _image_destination_relative_path(
                    image_ref.member_name
                )
                dest_path = _non_conflicting_image_destination(source_path, dest_path)
                destination_key = str(dest_path).casefold()
                conflicting_member = members_by_destination.get(destination_key)
                if conflicting_member is not None and conflicting_member != member_key:
                    raise _image_staging_destination_collision_between(
                        image_ref.member_name, conflicting_member
                    )
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(source_path), str(dest_path))
                destination = str(dest_path)
                destinations_by_member[member_key] = destination
                members_by_destination[destination_key] = member_key
            copied_paths[image_ref.original_path] = destination
        return copied_paths

    def _rewrite_image_paths(
        self,
        tree: ET.ElementTree,
        ost_path: Path,
        copied_paths: dict[str, str],
    ) -> None:
        root = tree.getroot()
        modified = False
        for page_elem in root.iter("BidPage"):
            for attr in _IMAGE_PATH_ATTRS:
                image_path = page_elem.get(attr)
                if image_path and image_path in copied_paths:
                    page_elem.set(attr, copied_paths[image_path])
                    modified = True
        if modified:
            tree.write(str(ost_path), encoding="unicode", xml_declaration=False)


def _is_supported_image_path(path: str) -> bool:
    return (
        PureWindowsPath(path.replace("/", "\\")).suffix.lower() in OSP_IMAGE_EXTENSIONS
    )


def _windows_path_parts(path: str) -> tuple[str, ...]:
    return PureWindowsPath(path.replace("/", "\\")).parts


def _resolve_image_member(
    image_path: str,
    image_members_by_path: dict[str, str],
) -> str | None:
    reference_parts = tuple(part.casefold() for part in _windows_path_parts(image_path))
    if reference_parts[0] == _IMAGE_MEMBER_ROOT.casefold():
        return image_members_by_path.get("\\".join(reference_parts))
    best_match: str | None = None
    best_match_depth = 0
    for member_name in image_members_by_path.values():
        member_parts = _windows_path_parts(member_name)[1:]
        member_parts_folded = tuple(part.casefold() for part in member_parts)
        member_depth = len(member_parts_folded)
        if (
            member_depth > best_match_depth
            and member_depth <= len(reference_parts)
            and reference_parts[-member_depth:] == member_parts_folded
        ):
            best_match = member_name
            best_match_depth = member_depth
    return best_match


def _image_destination_relative_path(member_name: str) -> Path:
    member_parts = _windows_path_parts(member_name)
    if any(_is_windows_device_name(part) for part in member_parts):
        raise _image_staging_name_is_a_reserved(member_name)
    filename = member_parts[-1]
    if len(member_parts) == _DIRECT_IMAGE_MEMBER_DEPTH:
        return Path(filename)
    return Path("Images") / _member_name_digest(member_name) / filename


def _member_name_digest(member_name: str) -> str:
    return hashlib.sha1(
        member_name.casefold().encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:16]


def _non_conflicting_image_destination(source_path: Path, dest_path: Path) -> Path:
    if not dest_path.exists() or _files_have_same_content(source_path, dest_path):
        return dest_path
    digest = _file_content_digest(source_path)
    for digest_length in (16, 32, len(digest)):
        candidate = dest_path.with_name(
            f"{dest_path.stem}-{digest[:digest_length]}{dest_path.suffix}"
        )
        if not candidate.exists() or _files_have_same_content(source_path, candidate):
            return candidate
    raise _image_staging_content_address_collision(dest_path.name)


def _files_have_same_content(first: Path, second: Path) -> bool:
    if not second.is_file():
        return False
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as first_stream, second.open("rb") as second_stream:
        while True:
            first_chunk = first_stream.read(1024 * 1024)
            second_chunk = second_stream.read(1024 * 1024)
            if first_chunk != second_chunk:
                return False
            if not first_chunk:
                return True


def _file_content_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cab_member_path(root: Path, member_name: str) -> Path:
    return root.joinpath(*_windows_path_parts(member_name))


def _short_member_name(member_name: str) -> str:
    return _member_name_digest(member_name) + PureWindowsPath(member_name).suffix


def _unpacked_member_path(root: Path, member_name: str) -> Path:
    if _is_safe_extract_root(root, (member_name,)):
        return _cab_member_path(root, member_name)
    return root / _short_member_name(member_name)


def _shorten_long_member_paths(root: Path, member_names: Iterable[str]) -> None:
    extended_root = Path(_cab_extract_output_dir(root))
    for member_name in member_names:
        if _is_safe_extract_root(root, (member_name,)):
            continue
        unpacked_path = _cab_member_path(extended_root, member_name)
        if unpacked_path.is_file():
            unpacked_path.replace(extended_root / _short_member_name(member_name))
