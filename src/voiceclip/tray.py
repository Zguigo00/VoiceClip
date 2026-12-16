"""Windows system tray icon and dynamic recent-history menu built with pystray + Pillow."""

from __future__ import annotations

from collections.abc import Callable
import logging
import threading

from PIL import Image, ImageDraw
import pystray

from voiceclip.controller import AppState, HistoryEntry
from voiceclip.ui_hud import truncate_preview

logger = logging.getLogger(__name__)


def build_tray_icon_image(recording: bool) -> Image.Image:
    """Render a crisp 64x64 microphone tray icon (dark slate idle / red recording)."""
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg_color = (220, 38, 38, 255) if recording else (30, 41, 59, 255)
    ring_color = (254, 202, 202, 255) if recording else (56, 189, 248, 255)
    fg_color = (255, 255, 255, 255)

    # Outer badge circle
    draw.ellipse((6, 6, size - 6, size - 6), fill=bg_color, outline=ring_color, width=6)

    # Microphone capsule
    draw.rounded_rectangle((46, 26, 82, 74), radius=18, fill=fg_color)
    # Microphone cradle arc
    draw.arc((34, 46, 94, 92), start=0, end=180, fill=fg_color, width=7)
    # Stand stem and base
    draw.line((64, 90, 64, 104), fill=fg_color, width=7)
    draw.line((46, 104, 82, 104), fill=fg_color, width=7)

    return img.resize((64, 64), Image.Resampling.LANCZOS)


class VoiceClipTray:
    """Manages the detached Windows system tray icon and dynamic context menu."""

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_copy_history: Callable[[int], None],
        on_clear_history: Callable[[], None],
        on_open_data_dir: Callable[[], None],
        on_quit: Callable[[], None],
        get_state: Callable[[], AppState],
        get_hotkey: Callable[[], str],
        get_history: Callable[[], list[HistoryEntry]],
    ) -> None:
        self._on_toggle = on_toggle
        self._on_open_settings = on_open_settings
        self._on_copy_history = on_copy_history
        self._on_clear_history = on_clear_history
        self._on_open_data_dir = on_open_data_dir
        self._on_quit = on_quit
        self._get_state = get_state
        self._get_hotkey = get_hotkey
        self._get_history = get_history

        self._idle_icon = build_tray_icon_image(recording=False)
        self._recording_icon = build_tray_icon_image(recording=True)
        self._lock = threading.Lock()
        self._icon: pystray.Icon | None = None
        self._last_recording: bool = False

    def build_menu_items(self) -> list[pystray.MenuItem]:
        """Build the current tray menu items reflecting state, hotkey, and recent history."""
        state = self._get_state()
        hotkey = self._get_hotkey()
        toggle_label = (
            f"停止录音 ({hotkey})" if state == AppState.RECORDING else f"开始录音 ({hotkey})"
        )

        history = self._get_history()
        if history:
            history_items: list[pystray.MenuItem] = []
            for idx, entry in enumerate(history):
                label = f"{idx + 1}. {truncate_preview(entry.text, max_chars=28)}"
                history_items.append(
                    pystray.MenuItem(
                        label,
                        self._make_copy_handler(idx),
                    )
                )
            history_items.append(pystray.Menu.SEPARATOR)
            history_items.append(
                pystray.MenuItem("清空历史", lambda _i, _m: self._on_clear_history())
            )
            history_menu = pystray.Menu(*history_items)
        else:
            history_menu = pystray.Menu(
                pystray.MenuItem("(暂无记录)", None, enabled=False)
            )

        return [
            pystray.MenuItem(
                toggle_label,
                lambda _i, _m: self._on_toggle(),
                default=True,
            ),
            pystray.MenuItem("最近识别", history_menu),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("设置...", lambda _i, _m: self._on_open_settings()),
            pystray.MenuItem("打开数据目录", lambda _i, _m: self._on_open_data_dir()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _i, _m: self._on_quit()),
        ]

    def start_detached(self) -> None:
        """Start the pystray icon in its own background Windows message thread."""
        with self._lock:
            if self._icon is not None:
                return
            icon = pystray.Icon(
                name="VoiceClip",
                icon=self._idle_icon,
                title="VoiceClip — 轻量语音转文字",
                menu=pystray.Menu(lambda: self.build_menu_items()),
            )
            self._icon = icon
            self._last_recording = False
        icon.run_detached()

    def refresh(self) -> None:
        """Refresh tray icon appearance and menu entries safely after state or history changes."""
        with self._lock:
            icon = self._icon
            if icon is None or not getattr(icon, "visible", False):
                return
            try:
                recording = self._get_state() == AppState.RECORDING
                if recording != self._last_recording:
                    icon.icon = self._recording_icon if recording else self._idle_icon
                    self._last_recording = recording
                icon.update_menu()
            except Exception:
                logger.exception("Failed to refresh tray icon")

    def stop(self) -> None:
        """Stop and remove the system tray icon cleanly."""
        with self._lock:
            icon = self._icon
            self._icon = None
            self._last_recording = False
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                logger.exception("Error stopping tray icon")

    def _make_copy_handler(self, idx: int) -> Callable[..., None]:
        def _handler(_icon: object, _item: object) -> None:
            self._on_copy_history(idx)

        return _handler
