"""Non-focus-stealing topmost floating pill HUD and single-threaded Tk UI host."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import logging
import queue
import tkinter as tk
from typing import Any

from voiceclip.audio import AudioDevice
from voiceclip.config import AppConfig
from voiceclip.controller import HudEvent
from voiceclip.ui_settings import open_settings_dialog

logger = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
GA_ROOT = 2

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL

if hasattr(_user32, "GetWindowLongPtrW"):
    _get_window_long_ptr = _user32.GetWindowLongPtrW
    _set_window_long_ptr = _user32.SetWindowLongPtrW
    _get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_window_long_ptr.restype = ctypes.c_ssize_t
    _set_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _set_window_long_ptr.restype = ctypes.c_ssize_t
else:
    _get_window_long_ptr = _user32.GetWindowLongW
    _set_window_long_ptr = _user32.SetWindowLongW
    _get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_window_long_ptr.restype = ctypes.c_long
    _set_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _set_window_long_ptr.restype = ctypes.c_long


def truncate_preview(text: str, max_chars: int = 36) -> str:
    """Truncate single-line preview text for compact pill/menu display."""
    normalized = " ".join(text.split())
    if len(normalized) <= max_chars:
        return normalized
    if max_chars <= 1:
        return "…"
    return normalized[: max_chars - 1] + "…"


def format_elapsed(seconds: float) -> str:
    """Format elapsed seconds as MM:SS."""
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def _resolve_root_hwnd(hwnd: int) -> int:
    root = _user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT)
    return int(root) if root else int(hwnd)


def apply_noactivate_styles(hwnd: int) -> None:
    """Apply WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST to a top-level HWND."""
    root_hwnd = _resolve_root_hwnd(hwnd)
    current = int(_get_window_long_ptr(wintypes.HWND(root_hwnd), GWL_EXSTYLE))
    updated = current | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    _set_window_long_ptr(wintypes.HWND(root_hwnd), GWL_EXSTYLE, updated)
    _user32.SetWindowPos(
        wintypes.HWND(root_hwnd),
        wintypes.HWND(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def _enable_dpi_awareness() -> None:
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


class UiHost:
    """Owns the single tkinter main loop for both the floating HUD pill and Settings window."""

    _BG = "#181C24"
    _BORDER = "#2F3847"
    _FG = "#F3F6FA"
    _MUTED = "#94A3B8"
    _BTN_BG = "#262E3D"
    _BTN_HOVER = "#354054"

    def __init__(
        self,
        on_stop_click: Callable[[], None],
        on_cancel_click: Callable[[], None],
    ) -> None:
        self._on_stop_click = on_stop_click
        self._on_cancel_click = on_cancel_click
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._root: tk.Tk | None = None
        self._pill: tk.Toplevel | None = None
        self._pill_hwnd: int = 0
        self._icon_label: tk.Label | None = None
        self._text_label: tk.Label | None = None
        self._level_canvas: tk.Canvas | None = None
        self._level_bars: list[int] = []
        self._actions_frame: tk.Frame | None = None
        self._hide_after_id: str | None = None
        self._settings_win: tk.Toplevel | None = None
        self._visible = False

    def post_hud(self, event: HudEvent) -> None:
        """Thread-safely enqueue a HUD update event."""
        self._queue.put(("hud", event))

    def post_open_settings(
        self,
        current_config: AppConfig,
        devices: list[AudioDevice],
        on_save: Callable[[AppConfig], tuple[bool, str]],
    ) -> None:
        """Thread-safely request opening (or focusing) the Settings dialog."""
        self._queue.put(("settings", (current_config, devices, on_save)))

    def post_quit(self) -> None:
        """Thread-safely shut down the Tk main loop."""
        self._queue.put(("quit", None))

    def run_forever(self) -> None:
        """Create hidden Tk root + floating HUD pill and run the UI event loop on main thread."""
        _enable_dpi_awareness()
        root = tk.Tk()
        root.withdraw()
        self._root = root
        self._build_pill(root)
        root.after(30, self._poll_queue)
        root.mainloop()

    def _build_pill(self, root: tk.Tk) -> None:
        pill = tk.Toplevel(root)
        pill.overrideredirect(True)
        pill.configure(bg=self._BORDER)
        pill.attributes("-topmost", True)
        pill.attributes("-alpha", 0.94)

        inner = tk.Frame(pill, bg=self._BG, padx=14, pady=9)
        inner.pack(padx=1, pady=1)

        font_main = ("Microsoft YaHei UI", 10)
        font_icon = ("Segoe UI Symbol", 11, "bold")
        font_btn = ("Microsoft YaHei UI", 9)

        self._icon_label = tk.Label(
            inner,
            text="●",
            bg=self._BG,
            fg="#EF4444",
            font=font_icon,
        )
        self._icon_label.pack(side="left", padx=(0, 8))

        self._text_label = tk.Label(
            inner,
            text="",
            bg=self._BG,
            fg=self._FG,
            font=font_main,
        )
        self._text_label.pack(side="left")

        canvas = tk.Canvas(
            inner,
            width=26,
            height=16,
            bg=self._BG,
            highlightthickness=0,
            bd=0,
        )
        self._level_canvas = canvas
        self._level_bars = []
        for i in range(4):
            x0 = 2 + i * 6
            bar = canvas.create_rectangle(x0, 12, x0 + 4, 15, fill="#EF4444", outline="")
            self._level_bars.append(bar)

        actions = tk.Frame(inner, bg=self._BG)
        self._actions_frame = actions

        stop_btn = tk.Label(
            actions,
            text="结束",
            bg=self._BTN_BG,
            fg=self._FG,
            font=font_btn,
            padx=8,
            pady=2,
            cursor="hand2",
        )
        stop_btn.pack(side="left", padx=(10, 4))
        stop_btn.bind("<Button-1>", lambda _e: self._on_stop_click())
        stop_btn.bind("<Enter>", lambda _e: stop_btn.configure(bg=self._BTN_HOVER))
        stop_btn.bind("<Leave>", lambda _e: stop_btn.configure(bg=self._BTN_BG))

        cancel_btn = tk.Label(
            actions,
            text="取消",
            bg=self._BG,
            fg=self._MUTED,
            font=font_btn,
            padx=6,
            pady=2,
            cursor="hand2",
        )
        cancel_btn.pack(side="left")
        cancel_btn.bind("<Button-1>", lambda _e: self._on_cancel_click())
        cancel_btn.bind("<Enter>", lambda _e: cancel_btn.configure(fg=self._FG))
        cancel_btn.bind("<Leave>", lambda _e: cancel_btn.configure(fg=self._MUTED))

        pill.update_idletasks()
        self._pill = pill
        self._pill_hwnd = _resolve_root_hwnd(pill.winfo_id())
        apply_noactivate_styles(self._pill_hwnd)
        self._hide_pill()

    def _poll_queue(self) -> None:
        root = self._root
        if root is None:
            return
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            if kind == "quit":
                self._cancel_auto_hide()
                try:
                    if self._settings_win is not None and self._settings_win.winfo_exists():
                        self._settings_win.destroy()
                except Exception:
                    pass
                root.quit()
                root.destroy()
                self._root = None
                return
            if kind == "hud":
                self._render_hud(payload)
            elif kind == "settings":
                cfg, devices, on_save = payload
                self._open_settings(cfg, devices, on_save)

        if self._root is not None:
            self._root.after(30, self._poll_queue)

    def _render_hud(self, event: HudEvent) -> None:
        if self._pill is None or self._icon_label is None or self._text_label is None:
            return

        self._cancel_auto_hide()
        if event.kind == "hidden":
            self._hide_pill()
            return

        show_actions = False
        show_level = False

        if event.kind == "recording":
            icon_char, icon_color = "●", "#EF4444"
            elapsed_str = format_elapsed(event.elapsed_s)
            if event.countdown_s is not None:
                text = f"录音中 {elapsed_str} · 还剩 {event.countdown_s}s"
                icon_color = "#F59E0B"
            else:
                text = f"录音中 {elapsed_str}"
            show_actions = True
            show_level = True
        elif event.kind == "downloading":
            icon_char, icon_color = "⬇", "#38BDF8"
            text = event.text or "正在下载语音模型..."
        elif event.kind == "loading":
            icon_char, icon_color = "⏳", "#F59E0B"
            text = event.text or "正在唤醒语音引擎..."
        elif event.kind == "transcribing":
            icon_char, icon_color = "⏳", "#60A5FA"
            text = event.text or "正在转写..."
        elif event.kind == "copied":
            icon_char, icon_color = "✓", "#22C55E"
            preview = truncate_preview(event.text, max_chars=36)
            if preview.startswith("语音模型已就绪"):
                text = preview
            else:
                text = f"已复制：{preview}"
        else:
            icon_char, icon_color = "!", "#F59E0B"
            text = truncate_preview(event.text or "操作失败", max_chars=44)

        self._icon_label.configure(text=icon_char, fg=icon_color)
        self._text_label.configure(text=text)

        if self._level_canvas is not None:
            if show_level:
                self._level_canvas.pack(side="left", padx=(8, 0))
                self._update_level_bars(event.level, icon_color)
            else:
                self._level_canvas.pack_forget()

        if self._actions_frame is not None:
            if show_actions:
                self._actions_frame.pack(side="left")
            else:
                self._actions_frame.pack_forget()

        self._show_pill_noactivate()

        if event.auto_hide_ms is not None and self._root is not None:
            self._hide_after_id = self._root.after(event.auto_hide_ms, self._hide_pill)

    def _update_level_bars(self, level: float, color: str) -> None:
        if self._level_canvas is None:
            return
        scaled = min(1.0, max(0.0, level * 12.0))
        weights = (0.55, 1.0, 0.85, 0.6)
        for idx, bar_id in enumerate(self._level_bars):
            x0 = 2 + idx * 6
            h = max(3, int(round(3 + 12 * scaled * weights[idx])))
            y0 = 15 - h
            self._level_canvas.coords(bar_id, x0, y0, x0 + 4, 15)
            self._level_canvas.itemconfigure(bar_id, fill=color)

    def _show_pill_noactivate(self) -> None:
        if self._pill is None or self._root is None:
            return
        self._pill.update_idletasks()
        w = self._pill.winfo_reqwidth()
        h = self._pill.winfo_reqheight()
        screen_w = self._root.winfo_screenwidth()
        screen_h = self._root.winfo_screenheight()
        x = max(8, (screen_w - w) // 2)
        y = max(8, screen_h - h - 72)

        self._pill.geometry(f"{w}x{h}+{x}+{y}")
        if not self._visible:
            apply_noactivate_styles(self._pill_hwnd)
            _user32.ShowWindow(wintypes.HWND(self._pill_hwnd), SW_SHOWNOACTIVATE)
            self._visible = True
        _user32.SetWindowPos(
            wintypes.HWND(self._pill_hwnd),
            wintypes.HWND(HWND_TOPMOST),
            x,
            y,
            w,
            h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )

    def _hide_pill(self) -> None:
        self._cancel_auto_hide()
        if self._pill_hwnd:
            _user32.ShowWindow(wintypes.HWND(self._pill_hwnd), SW_HIDE)
        self._visible = False

    def _cancel_auto_hide(self) -> None:
        if self._hide_after_id is not None and self._root is not None:
            try:
                self._root.after_cancel(self._hide_after_id)
            except Exception:
                pass
        self._hide_after_id = None

    def _open_settings(
        self,
        current_config: AppConfig,
        devices: list[AudioDevice],
        on_save: Callable[[AppConfig], tuple[bool, str]],
    ) -> None:
        if self._root is None:
            return
        if self._settings_win is not None:
            try:
                if self._settings_win.winfo_exists():
                    self._settings_win.lift()
                    self._settings_win.focus_force()
                    return
            except Exception:
                self._settings_win = None
        self._settings_win = open_settings_dialog(
            parent=self._root,
            current_config=current_config,
            devices=devices,
            on_save=on_save,
        )
