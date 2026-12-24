"""Another program that holds a file open, with a real Windows handle."""

import ctypes
from ctypes import wintypes

GENERIC_READ = 0x80000000
SHARE_NOTHING = 0
SHARE_READING = 1
OPEN_EXISTING = 3


class OtherProgram:
    def __init__(self, path, sharing=SHARE_NOTHING):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        self._close_handle = kernel.CloseHandle
        self._close_handle.argtypes = [wintypes.HANDLE]
        self._handle = kernel.CreateFileW(
            str(path), GENERIC_READ, sharing, None, OPEN_EXISTING, 0, None
        )
        if self._handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())

    def let_go(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            self._close_handle(handle)
