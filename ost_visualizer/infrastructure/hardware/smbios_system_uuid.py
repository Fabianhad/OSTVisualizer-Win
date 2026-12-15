import ctypes
import struct
import uuid
from ctypes import wintypes

from ...domain.services.hardware_identity import (
    HardwareIdentityError,
    is_usable_identity_uuid,
)

_RAW_SMBIOS_PROVIDER = int.from_bytes(b"RSMB", byteorder="big")
_RAW_SMBIOS_HEADER_SIZE = 8
_SMBIOS_STRUCTURE_HEADER_SIZE = 4
_SYSTEM_INFORMATION_TYPE = 1
_END_OF_TABLE_TYPE = 127
_SYSTEM_UUID_OFFSET = 8
_SYSTEM_UUID_LENGTH = 16


def _smbios_firmware_table_header_is_malformed() -> HardwareIdentityError:
    return HardwareIdentityError("The SMBIOS firmware table header is malformed")


def _smbios_firmware_table_length_is_invalid() -> HardwareIdentityError:
    return HardwareIdentityError("The SMBIOS firmware table length is invalid")


def _smbios_firmware_table_contains_conflicting_system() -> HardwareIdentityError:
    return HardwareIdentityError(
        "The SMBIOS firmware table contains conflicting System UUIDs"
    )


def _smbios_system_uuid_field_is_truncated() -> HardwareIdentityError:
    return HardwareIdentityError("The SMBIOS System UUID field is truncated")


def _smbios_firmware_table_grew(size, written) -> HardwareIdentityError:
    return HardwareIdentityError(
        "The SMBIOS firmware table grew while it was being read "
        "(allocated "
        f"{size}"
        " bytes, now requires "
        f"{written}"
        ")",
    )


def _smbios_structure_header_is_truncated() -> HardwareIdentityError:
    return HardwareIdentityError("An SMBIOS structure header is truncated")


def _smbios_structure_length_is_invalid() -> HardwareIdentityError:
    return HardwareIdentityError("An SMBIOS structure length is invalid")


def _smbios_structure_is_truncated() -> HardwareIdentityError:
    return HardwareIdentityError("An SMBIOS structure is truncated")


def _smbios_string_table_is_unterminated() -> HardwareIdentityError:
    return HardwareIdentityError("An SMBIOS string table is unterminated")


def _windows_smbios_firmware_api_is_unavailable() -> HardwareIdentityError:
    return HardwareIdentityError("The Windows SMBIOS firmware API is unavailable")


_TABLE_SIZE_QUERY_FAILED = "Unable to query the SMBIOS firmware table size"
_TABLE_READ_FAILED = "Unable to read the SMBIOS firmware table"


class SmbiosSystemUuidReader:
    def __init__(self, kernel32=None) -> None:
        self._api = (
            ctypes.WinDLL("kernel32", use_last_error=True)
            if kernel32 is None
            else kernel32
        )
        self._configure_api()

    def read_system_uuid(self) -> uuid.UUID | None:
        raw_smbios = self._read_raw_smbios()
        return parse_smbios_system_uuid(raw_smbios)

    def _configure_api(self) -> None:
        try:
            function = self._api.GetSystemFirmwareTable
            function.argtypes = [
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.LPVOID,
                wintypes.DWORD,
            ]
            function.restype = wintypes.UINT
        except AttributeError as exc:
            raise _windows_smbios_firmware_api_is_unavailable() from exc

    def _read_raw_smbios(self) -> bytes:
        ctypes.set_last_error(0)
        size = self._api.GetSystemFirmwareTable(
            _RAW_SMBIOS_PROVIDER,
            0,
            None,
            0,
        )
        if not size:
            raise _firmware_api_error(_TABLE_SIZE_QUERY_FAILED)
        buffer = ctypes.create_string_buffer(size)
        ctypes.set_last_error(0)
        written = self._api.GetSystemFirmwareTable(
            _RAW_SMBIOS_PROVIDER,
            0,
            buffer,
            size,
        )
        if not written:
            raise _firmware_api_error(_TABLE_READ_FAILED)
        if written > size:
            raise _smbios_firmware_table_grew(size, written)
        return buffer.raw[:written]


def _firmware_api_error(message: str) -> HardwareIdentityError:
    error_code = ctypes.get_last_error()
    if not error_code:
        return HardwareIdentityError(
            f"{message} (Windows did not report an error code)"
        )
    error_text = ctypes.FormatError(error_code).strip()
    return HardwareIdentityError(
        f"{message} (Windows error {error_code}: {error_text})"
    )


def parse_smbios_system_uuid(raw_smbios: bytes) -> uuid.UUID | None:
    if len(raw_smbios) < _RAW_SMBIOS_HEADER_SIZE:
        raise _smbios_firmware_table_header_is_malformed()
    major, minor, table_length = _parse_raw_header(raw_smbios)
    table_end = _RAW_SMBIOS_HEADER_SIZE + table_length
    if table_length <= 0 or table_end > len(raw_smbios):
        raise _smbios_firmware_table_length_is_invalid()
    table = raw_smbios[_RAW_SMBIOS_HEADER_SIZE:table_end]
    identifiers = _collect_system_uuids(table, major, minor)
    if not identifiers:
        return None
    if len(identifiers) != 1:
        raise _smbios_firmware_table_contains_conflicting_system()
    return next(iter(identifiers))


def _parse_raw_header(raw_smbios: bytes) -> tuple[int, int, int]:
    _calling_method, major, minor, _revision, table_length = struct.unpack_from(
        "<BBBBI",
        raw_smbios,
        0,
    )
    return major, minor, table_length


def _collect_system_uuids(
    table: bytes,
    major: int,
    minor: int,
) -> set[uuid.UUID]:
    identifiers = set()
    offset = 0
    while offset < len(table):
        if offset + _SMBIOS_STRUCTURE_HEADER_SIZE > len(table):
            raise _smbios_structure_header_is_truncated()
        structure_type = table[offset]
        structure_length = table[offset + 1]
        if structure_length < _SMBIOS_STRUCTURE_HEADER_SIZE:
            raise _smbios_structure_length_is_invalid()
        formatted_end = offset + structure_length
        if formatted_end > len(table):
            raise _smbios_structure_is_truncated()
        strings_end = table.find(b"\x00\x00", formatted_end)
        if strings_end < 0:
            raise _smbios_string_table_is_unterminated()
        if structure_type == _SYSTEM_INFORMATION_TYPE:
            identifier = _parse_system_information_uuid(
                table[offset:formatted_end],
                major,
                minor,
            )
            if identifier is not None:
                identifiers.add(identifier)
        offset = strings_end + 2
        if structure_type == _END_OF_TABLE_TYPE:
            break
    return identifiers


def _parse_system_information_uuid(
    structure: bytes,
    major: int,
    minor: int,
) -> uuid.UUID | None:
    uuid_end = _SYSTEM_UUID_OFFSET + _SYSTEM_UUID_LENGTH
    if len(structure) < uuid_end:
        raise _smbios_system_uuid_field_is_truncated()
    raw_uuid = structure[_SYSTEM_UUID_OFFSET:uuid_end]
    identifier = (
        uuid.UUID(bytes_le=raw_uuid)
        if (major, minor) >= (2, 6)
        else uuid.UUID(bytes=raw_uuid)
    )
    return identifier if is_usable_identity_uuid(identifier) else None
