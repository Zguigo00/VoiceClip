"""Windows OS primitives: single-instance mutex, HKCU autostart, and info dialog."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import winreg

ERROR_ALREADY_EXISTS = 183
MB_ICONINFORMATION = 0x00000040
MB_TOPMOST = 0x00040000

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
_user32.MessageBoxW.restype = ctypes.c_int


class SingleInstanceMutex:
    """Process-wide named Windows mutex preventing duplicate VoiceClip instances."""

    def __init__(self, name: str = "Local\\VoiceClipSingleInstanceMutex") -> None:
        self._name = name
        self._handle: int | None = None

    def acquire(self) -> bool:
        """Attempt to acquire the named mutex; returns False if already held."""
        if self._handle is not None:
            return True
        ctypes.set_last_error(0)
        handle = _kernel32.CreateMutexW(None, False, self._name)
        if not handle:
            return False
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False
        self._handle = int(handle)
        return True

    def release(self) -> None:
        """Release the mutex handle if currently acquired."""
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> SingleInstanceMutex:
        self.acquire()
        return self

    def __exit__(self, *args: object) -> None:
        self.release()


def build_autostart_command(pythonw_path: Path, project_root: Path) -> str:
    """Build a console-free Windows startup command pointing to pythonw.exe -m voiceclip."""
    _ = project_root
    return f'"{pythonw_path}" -m voiceclip'


def set_autostart(
    enabled: bool,
    command: str | None = None,
    reg_subkey: str = r"Software\Microsoft\Windows\CurrentVersion\Run",
    value_name: str = "VoiceClip",
) -> None:
    """Enable or disable HKCU Run autostart without requiring administrator privileges."""
    if enabled:
        if not command:
            raise ValueError("command is required when enabling autostart")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_subkey) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, value_name)
        except FileNotFoundError:
            pass


def get_autostart(
    reg_subkey: str = r"Software\Microsoft\Windows\CurrentVersion\Run",
    value_name: str = "VoiceClip",
) -> bool:
    """Return True if the HKCU Run registry entry exists and is non-empty."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return bool(isinstance(value, str) and value.strip())
    except FileNotFoundError:
        return False


def show_info_box(title: str, message: str) -> None:
    """Display a native Windows informational message box."""
    _user32.MessageBoxW(None, message, title, MB_ICONINFORMATION | MB_TOPMOST)
