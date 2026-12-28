"""Windows allocation size for a regular workspace file (default data stream)."""
import ctypes
from ctypes import wintypes


# FILE_STANDARD_INFO uses one-byte BOOLEANs, not four-byte BOOLs.
class FileStandardInfo(ctypes.Structure):
    _fields_ = [
        ("AllocationSize", ctypes.c_int64),
        ("EndOfFile", ctypes.c_int64),
        ("NumberOfLinks", ctypes.c_uint32),
        ("DeletePending", ctypes.c_ubyte),
        ("Directory", ctypes.c_ubyte),
    ]


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
create = kernel.CreateFileW
create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
create.restype = wintypes.HANDLE
query = kernel.GetFileInformationByHandleEx
query.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
query.restype = wintypes.BOOL
close = kernel.CloseHandle
close.argtypes = [wintypes.HANDLE]
close.restype = wintypes.BOOL

SHARE_READ_WRITE_DELETE = 0x1 | 0x2 | 0x4
OPEN_EXISTING = 3
OPEN_REPARSE_POINT = 0x00200000
FILE_STANDARD_INFO_CLASS = 1
INVALID_HANDLE = wintypes.HANDLE(-1).value


def allocation(path):
    # Metadata only. Allow the scanner to continue writing or removing files.
    handle = create(path, 0, SHARE_READ_WRITE_DELETE, None, OPEN_EXISTING, OPEN_REPARSE_POINT, None)
    if handle == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileStandardInfo()
        if not query(handle, FILE_STANDARD_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.Directory or info.AllocationSize < 0:
            raise OSError("unexpected file allocation")
        return info.AllocationSize
    finally:
        close(handle)
