"""Windows RegisterHotKey global hotkey parser and dedicated message-loop manager."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import logging
import queue
import threading

logger = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_APP_COMMAND = WM_APP + 1

HOTKEY_ID_TOGGLE = 1
HOTKEY_ID_CANCEL = 2
VK_ESCAPE = 0x1B

_MODIFIER_MAP: dict[str, tuple[int, str]] = {
    "ctrl": (MOD_CONTROL, "Ctrl"),
    "control": (MOD_CONTROL, "Ctrl"),
    "alt": (MOD_ALT, "Alt"),
    "shift": (MOD_SHIFT, "Shift"),
    "win": (MOD_WIN, "Win"),
    "super": (MOD_WIN, "Win"),
}

_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")

_SPECIAL_KEYS: dict[str, tuple[int, str]] = {
    "space": (0x20, "Space"),
    "tab": (0x09, "Tab"),
    "enter": (0x0D, "Enter"),
    "return": (0x0D, "Enter"),
    "backspace": (0x08, "Backspace"),
    "insert": (0x2D, "Insert"),
    "delete": (0x2E, "Delete"),
    "home": (0x24, "Home"),
    "end": (0x23, "End"),
    "pageup": (0x21, "PageUp"),
    "pagedown": (0x22, "PageDown"),
    "up": (0x26, "Up"),
    "down": (0x28, "Down"),
    "left": (0x25, "Left"),
    "right": (0x27, "Right"),
    "`": (0xC0, "`"),
    "backquote": (0xC0, "`"),
    "grave": (0xC0, "`"),
}
for _i in range(1, 13):
    _SPECIAL_KEYS[f"f{_i}"] = (0x6F + _i, f"F{_i}")
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _SPECIAL_KEYS[_ch] = (ord(_ch.upper()), _ch.upper())
for _d in "0123456789":
    _SPECIAL_KEYS[_d] = (ord(_d), _d)


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.PeekMessageW.argtypes = [
    ctypes.POINTER(_MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(_MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.GetMessageW.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = [
    wintypes.DWORD,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.PostThreadMessageW.restype = wintypes.BOOL

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetCurrentThreadId.argtypes = []
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD


@dataclass(frozen=True, slots=True)
class HotkeySpec:
    """Parsed Win32 RegisterHotKey specification."""

    modifiers: int
    vk: int
    canonical: str


def parse_hotkey(hotkey: str) -> HotkeySpec:
    """Parse a human-readable hotkey like 'Alt+Space' or 'Ctrl+Shift+F9' into a HotkeySpec."""
    if not isinstance(hotkey, str) or not hotkey.strip():
        raise ValueError("快捷键不能为空")

    raw_parts = [part.strip() for part in hotkey.split("+") if part.strip()]
    if not raw_parts:
        raise ValueError("快捷键不能为空")

    modifiers = 0
    seen_mods: set[str] = set()
    key_spec: tuple[int, str] | None = None

    for part in raw_parts:
        lower = part.lower()
        if lower in _MODIFIER_MAP:
            flag, label = _MODIFIER_MAP[lower]
            modifiers |= flag
            seen_mods.add(label)
        elif lower in _SPECIAL_KEYS:
            if key_spec is not None:
                raise ValueError(f"快捷键包含多个主键: {hotkey}")
            key_spec = _SPECIAL_KEYS[lower]
        else:
            raise ValueError(f"不支持的按键: {part}")

    if key_spec is None:
        raise ValueError(f"快捷键缺少主键: {hotkey}")

    vk, key_label = key_spec
    ordered_mods = [m for m in _MODIFIER_ORDER if m in seen_mods]
    canonical = "+".join([*ordered_mods, key_label])
    return HotkeySpec(modifiers=modifiers | MOD_NOREPEAT, vk=vk, canonical=canonical)


class HotkeyManager:
    """Runs a dedicated Win32 message thread owning RegisterHotKey bindings."""

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        self._on_toggle = on_toggle
        self._on_cancel = on_cancel
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._commands: queue.Queue[tuple[str, object, threading.Event, list[bool]]] = queue.Queue()
        self._current_spec: HotkeySpec | None = None
        self._is_registered = False
        self._cancel_registered = False
        self._stopped = False

    @property
    def is_registered(self) -> bool:
        return self._is_registered

    def start(self, hotkey: str) -> bool:
        """Start the Win32 hotkey thread and register the toggle hotkey."""
        try:
            spec = parse_hotkey(hotkey)
        except ValueError as exc:
            logger.warning("Invalid hotkey %r on start: %s", hotkey, exc)
            return False
        if self._thread is None or not self._thread.is_alive():
            self._stopped = False
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="voiceclip-hotkey",
                daemon=True,
            )
            self._thread.start()
            self._ready.wait(timeout=3.0)
        return self._send_command("update_toggle", spec)

    def update_hotkey(self, hotkey: str) -> bool:
        """Update the toggle hotkey, restoring the previous one if registration fails."""
        try:
            spec = parse_hotkey(hotkey)
        except ValueError:
            return False
        if self._thread is None or not self._thread.is_alive():
            return self.start(spec.canonical)
        return self._send_command("update_toggle", spec)

    def set_cancel_enabled(self, enabled: bool) -> None:
        """Dynamically enable or disable global Esc cancellation while recording."""
        if self._thread is None or not self._thread.is_alive():
            return
        self._send_command("set_cancel", bool(enabled))

    def stop(self) -> None:
        """Unregister hotkeys and terminate the Win32 message thread cleanly."""
        self._stopped = True
        thread = self._thread
        tid = self._thread_id
        if thread is not None and thread.is_alive() and tid:
            _user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = 0
        self._is_registered = False
        self._cancel_registered = False
        self._current_spec = None

    def _send_command(self, op: str, payload: object) -> bool:
        done = threading.Event()
        result: list[bool] = [False]
        self._commands.put((op, payload, done, result))
        if self._thread_id:
            _user32.PostThreadMessageW(self._thread_id, WM_APP_COMMAND, 0, 0)
        done.wait(timeout=3.0)
        return result[0]

    def _run_loop(self) -> None:
        self._thread_id = int(_kernel32.GetCurrentThreadId())
        msg = _MSG()
        # Force creation of this thread's Win32 message queue before accepting commands.
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._ready.set()

        try:
            while True:
                ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_APP_COMMAND:
                    self._drain_commands()
                elif msg.message == WM_HOTKEY:
                    hotkey_id = int(msg.wParam)
                    if hotkey_id == HOTKEY_ID_TOGGLE:
                        self._dispatch(self._on_toggle)
                    elif hotkey_id == HOTKEY_ID_CANCEL:
                        self._dispatch(self._on_cancel)
        finally:
            if self._cancel_registered:
                _user32.UnregisterHotKey(None, HOTKEY_ID_CANCEL)
                self._cancel_registered = False
            if self._is_registered:
                _user32.UnregisterHotKey(None, HOTKEY_ID_TOGGLE)
                self._is_registered = False

    def _drain_commands(self) -> None:
        while True:
            try:
                op, payload, done, result = self._commands.get_nowait()
            except queue.Empty:
                break
            try:
                if op == "update_toggle":
                    assert isinstance(payload, HotkeySpec)
                    result[0] = self._apply_toggle_spec(payload)
                elif op == "set_cancel":
                    result[0] = self._apply_cancel(bool(payload))
            finally:
                done.set()

    def _apply_toggle_spec(self, spec: HotkeySpec) -> bool:
        if self._is_registered and self._current_spec == spec:
            return True

        prev_spec = self._current_spec if self._is_registered else None
        if self._is_registered:
            _user32.UnregisterHotKey(None, HOTKEY_ID_TOGGLE)
            self._is_registered = False

        if _user32.RegisterHotKey(None, HOTKEY_ID_TOGGLE, spec.modifiers, spec.vk):
            self._current_spec = spec
            self._is_registered = True
            return True

        # Restore previous binding on conflict so user isn't left without a hotkey.
        if prev_spec is not None:
            if _user32.RegisterHotKey(None, HOTKEY_ID_TOGGLE, prev_spec.modifiers, prev_spec.vk):
                self._current_spec = prev_spec
                self._is_registered = True
        return False

    def _apply_cancel(self, enabled: bool) -> bool:
        if enabled and not self._cancel_registered:
            ok = bool(_user32.RegisterHotKey(None, HOTKEY_ID_CANCEL, MOD_NOREPEAT, VK_ESCAPE))
            self._cancel_registered = ok
            return ok
        if not enabled and self._cancel_registered:
            _user32.UnregisterHotKey(None, HOTKEY_ID_CANCEL)
            self._cancel_registered = False
        return True

    def _dispatch(self, callback: Callable[[], None]) -> None:
        def _safe() -> None:
            try:
                callback()
            except Exception:
                logger.exception("Unhandled error in hotkey callback")

        threading.Thread(target=_safe, name="voiceclip-hotkey-cb", daemon=True).start()
