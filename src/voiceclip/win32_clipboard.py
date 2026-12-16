"""Windows Unicode clipboard helpers with retry on OpenClipboard contention."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import time

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


class ClipboardError(RuntimeError):
    """Raised when the Windows clipboard cannot be opened or updated."""


def _open_clipboard() -> bool:
    return bool(_user32.OpenClipboard(None))


def _acquire_clipboard(retries: int, retry_delay_s: float) -> None:
    attempts = max(1, retries)
    for idx in range(attempts):
        if _open_clipboard():
            return
        if idx < attempts - 1:
            time.sleep(retry_delay_s)
    raise ClipboardError("无法打开 Windows 剪贴板（可能正被其他应用占用）")


def set_clipboard_text(
    text: str,
    retries: int = 5,
    retry_delay_s: float = 0.03,
) -> None:
    """Write Unicode text to the Windows clipboard with brief retries on lock contention."""
    _acquire_clipboard(retries=retries, retry_delay_s=retry_delay_s)
    hglobal = None
    try:
        if not _user32.EmptyClipboard():
            raise ClipboardError("无法清空 Windows 剪贴板")
        encoded = (text + "\0").encode("utf-16-le")
        hglobal = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hglobal:
            raise ClipboardError("GlobalAlloc 失败")
        ptr = _kernel32.GlobalLock(hglobal)
        if not ptr:
            raise ClipboardError("GlobalLock 失败")
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            _kernel32.GlobalUnlock(hglobal)
        if not _user32.SetClipboardData(CF_UNICODETEXT, hglobal):
            raise ClipboardError("SetClipboardData 失败")
        # Ownership of hglobal transfers to the OS once SetClipboardData succeeds.
        hglobal = None
    finally:
        if hglobal:
            _kernel32.GlobalFree(hglobal)
        _user32.CloseClipboard()


def get_clipboard_text(
    retries: int = 5,
    retry_delay_s: float = 0.03,
) -> str:
    """Read Unicode text from the Windows clipboard; returns empty string if non-text."""
    _acquire_clipboard(retries=retries, retry_delay_s=retry_delay_s)
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()
