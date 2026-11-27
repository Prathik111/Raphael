"""Bounded reads whose opened handle is independently checked against the root."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path


def _opened_path(fd: int) -> Path:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        get_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        get_path.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_path(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise OSError("Could not establish opened file location")
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return Path(value)
    descriptor = Path("/proc/self/fd") / str(fd)
    if not descriptor.exists():
        raise OSError("Handle-based file confinement is unavailable on this platform")
    return Path(os.readlink(descriptor))


def read_snapshot(root: str, relative: str, limit: int = 1000000, path_guard=None, single_link: bool = False, expected_root: tuple[int, int] | None = None) -> bytes:
    base = Path(root).resolve(strict=True)
    def check_root():
        if expected_root is not None:
            info = base.stat()
            if base != Path(root).absolute() or (info.st_dev, info.st_ino) != expected_root:
                raise ValueError("The selected root directory was replaced")
    check_root()
    target = (base / relative).resolve(strict=True)
    if not target.is_relative_to(base):
        raise ValueError("File escapes the verification root")
    if path_guard:
        path_guard(target)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(target, flags)
    try:
        actual = _opened_path(fd)
        check_root()
        if not actual.is_relative_to(base):
            raise ValueError("Opened file escapes the verification root")
        if path_guard:
            path_guard(actual)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit or (single_link and before.st_nlink != 1):
            raise ValueError("File is not a bounded regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        # Compare bytes from the same open file. Metadata alone can miss a
        # same-size rewrite when the timestamp is restored or has coarse precision.
        os.lseek(fd, 0, os.SEEK_SET)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            confirmation = stream.read(limit + 1)
        after = os.fstat(fd)
        current = os.stat(target, follow_symlinks=False)
        check_root()
        def identity(info):
            # Windows stat/fstat can expose creation/change time differently.
            # Compare ctime only across the same descriptor API, and use stable
            # object identity + size/mtime when checking the pathname afterwards.
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if (len(data) > limit or confirmation != data or identity(before) != identity(after)
                or before.st_ctime_ns != after.st_ctime_ns or identity(after) != identity(current)
                or (single_link and after.st_nlink != 1)):
            raise ValueError("File changed or exceeded the snapshot limit during verification")
        return data
    finally:
        os.close(fd)
