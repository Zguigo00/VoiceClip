"""Core VoiceClip state machine coordinating recording, model lifecycle, clipboard, and history."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
import logging
import math
import threading
import time
from typing import Any, Literal

import numpy as np

from voiceclip.audio import AudioError, MAX_RECORDING_SECONDS, MIN_RECORDING_SECONDS
from voiceclip.config import AppConfig
from voiceclip.model_manager import ModelDownloadError
from voiceclip.win32_clipboard import ClipboardError
from voiceclip.win32_hotkey import parse_hotkey

logger = logging.getLogger(__name__)

MAX_HISTORY = 10
COPIED_AUTO_HIDE_MS = 2500
ERROR_AUTO_HIDE_MS = 3500
READY_AUTO_HIDE_MS = 2500
TICK_INTERVAL_S = 0.04
MIN_PEAK_AMPLITUDE = 0.002


class AppState(str, Enum):
    """High-level application states."""

    IDLE = "idle"
    DOWNLOADING = "downloading"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"


HudKind = Literal[
    "hidden",
    "downloading",
    "loading",
    "recording",
    "transcribing",
    "copied",
    "error",
]


@dataclass(frozen=True, slots=True)
class HudEvent:
    """State update rendered by the non-focus-stealing floating pill HUD."""

    kind: HudKind
    text: str = ""
    elapsed_s: float = 0.0
    countdown_s: int | None = None
    level: float = 0.0
    progress_pct: int | None = None
    auto_hide_ms: int | None = None


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """An in-memory transcript history item."""

    text: str
    timestamp: float


class VoiceClipController:
    """Orchestrates hotkey events, recording, SenseVoice inference, clipboard, and settings."""

    def __init__(
        self,
        config: AppConfig,
        config_saver: Callable[[AppConfig], None],
        model_manager: Any,
        recognizer: Any,
        recorder: Any,
        clipboard_setter: Callable[[str], None],
        hotkey_manager: Any,
        on_hud: Callable[[HudEvent], None],
        on_state_change: Callable[[AppState], None] | None = None,
        on_history_change: Callable[[list[HistoryEntry]], None] | None = None,
        autostart_setter: Callable[[bool], None] | None = None,
        max_recording_s: float = MAX_RECORDING_SECONDS,
        warning_start_s: float = 25.0,
        min_recording_s: float = MIN_RECORDING_SECONDS,
        min_peak_amplitude: float = MIN_PEAK_AMPLITUDE,
    ) -> None:
        self._config = replace(config)
        self._config_saver = config_saver
        self._model_manager = model_manager
        self._recognizer = recognizer
        self._recorder = recorder
        self._clipboard_setter = clipboard_setter
        self._hotkey_manager = hotkey_manager
        self._on_hud = on_hud
        self._on_state_change = on_state_change
        self._on_history_change = on_history_change
        self._autostart_setter = autostart_setter
        self._max_recording_s = float(max_recording_s)
        self._warning_start_s = float(warning_start_s)
        self._min_recording_s = float(min_recording_s)
        self._min_peak_amplitude = float(min_peak_amplitude)

        self._lock = threading.Lock()
        self._op_lock = threading.Lock()
        self._hud_lock = threading.Lock()
        self._state = AppState.IDLE
        self._history: list[HistoryEntry] = []
        self._session_id = 0
        self._tick_stop = threading.Event()
        self._shutdown = threading.Event()

    @property
    def state(self) -> AppState:
        with self._lock:
            return self._state

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return replace(self._config)

    @property
    def history(self) -> list[HistoryEntry]:
        with self._lock:
            return list(self._history)

    def start(self) -> bool:
        """Start global hotkey listening and trigger initial model download if needed."""
        hotkey = self.config.hotkey
        ok = bool(self._hotkey_manager.start(hotkey))
        if not ok:
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text=f"快捷键 {hotkey} 已被占用，请在托盘设置中更换",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
        if not self._model_manager.is_ready():
            self._start_model_download()
        return ok

    def toggle_recording(self) -> None:
        """Toggle between IDLE and RECORDING; ignored during DOWNLOADING or TRANSCRIBING."""
        if self._shutdown.is_set():
            return
        action: str | None = None
        session_id = 0
        with self._op_lock:
            if self._shutdown.is_set():
                return
            with self._lock:
                current = self._state
                session_id = self._session_id

            if current in (AppState.DOWNLOADING, AppState.TRANSCRIBING):
                return
            if current == AppState.RECORDING:
                action = "finish"
            elif not self._model_manager.is_ready():
                action = "download"
            else:
                self._begin_recording_locked()
                return

        if action == "finish":
            self._finish_recording(session_id)
        elif action == "download":
            self._start_model_download()

    def cancel_recording(self) -> None:
        """Cancel an active recording without modifying the clipboard."""
        with self._op_lock:
            with self._lock:
                if self._state != AppState.RECORDING:
                    return
                self._session_id += 1
                self._tick_stop.set()
                self._state = AppState.IDLE

            self._hotkey_manager.set_cancel_enabled(False)
            try:
                self._recorder.cancel()
            except Exception:
                logger.exception("Error cancelling audio recorder")

        self._notify_state(AppState.IDLE)
        self._emit_hud(HudEvent(kind="hidden"))

    def copy_history_item(self, index: int) -> bool:
        """Copy a recent history item back to the Windows clipboard."""
        with self._lock:
            if index < 0 or index >= len(self._history):
                return False
            text = self._history[index].text

        try:
            self._clipboard_setter(text)
        except ClipboardError:
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text="剪贴板正被占用，请重试",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return False

        self._emit_hud(
            HudEvent(
                kind="copied",
                text=text,
                auto_hide_ms=COPIED_AUTO_HIDE_MS,
            )
        )
        return True

    def clear_history(self) -> None:
        """Clear all in-memory transcript history entries."""
        with self._lock:
            self._history.clear()
        self._notify_history()

    def apply_settings(self, new_config: AppConfig) -> tuple[bool, str]:
        """Validate and apply updated settings, rolling back live state on partial failure."""
        try:
            parsed = parse_hotkey(new_config.hotkey)
        except ValueError as exc:
            return False, str(exc)

        updated = replace(
            new_config,
            hotkey=parsed.canonical,
            idle_unload_minutes=max(0, int(new_config.idle_unload_minutes)),
        )
        prev = self.config
        prev_was_registered = bool(getattr(self._hotkey_manager, "is_registered", True))

        needs_hotkey_update = (updated.hotkey != prev.hotkey) or (not prev_was_registered)
        hotkey_updated = False
        autostart_updated = False
        devices_updated = False

        def _rollback() -> None:
            if devices_updated:
                self._recorder.set_device_name(prev.mic_device)
                self._recognizer.set_idle_timeout(float(prev.idle_unload_minutes) * 60.0)
            if autostart_updated and self._autostart_setter is not None:
                try:
                    self._autostart_setter(prev.autostart)
                except Exception:
                    logger.exception("Failed to roll back autostart setting")
            if hotkey_updated and updated.hotkey != prev.hotkey:
                try:
                    self._hotkey_manager.update_hotkey(prev.hotkey)
                except Exception:
                    logger.exception("Failed to roll back hotkey setting")

        if needs_hotkey_update:
            if not self._hotkey_manager.update_hotkey(updated.hotkey):
                return False, f"快捷键 {updated.hotkey} 已被其他软件占用"
            hotkey_updated = True

        if self._autostart_setter is not None and updated.autostart != prev.autostart:
            try:
                self._autostart_setter(updated.autostart)
                autostart_updated = True
            except Exception as exc:
                logger.exception("Failed to update autostart setting")
                _rollback()
                return False, f"开机自启设置失败：{exc}"

        self._recorder.set_device_name(updated.mic_device)
        self._recognizer.set_idle_timeout(float(updated.idle_unload_minutes) * 60.0)
        devices_updated = True

        try:
            self._config_saver(updated)
        except Exception as exc:
            logger.exception("Failed to save configuration")
            _rollback()
            return False, f"保存配置失败：{exc}"

        with self._lock:
            self._config = updated

        self._notify_state(self.state)
        return True, ""

    def shutdown(self) -> None:
        """Stop timers, cancel active capture, release hotkeys/model, and wipe memory history."""
        self._shutdown.set()
        self._tick_stop.set()
        with self._op_lock:
            if self.state == AppState.RECORDING:
                try:
                    self._recorder.cancel()
                except Exception:
                    pass
            try:
                self._hotkey_manager.set_cancel_enabled(False)
                self._hotkey_manager.stop()
            except Exception:
                logger.exception("Error stopping hotkey manager")
            try:
                self._recognizer.close()
            except Exception:
                logger.exception("Error closing recognizer")
            with self._lock:
                self._session_id += 1
                self._history.clear()
                self._state = AppState.IDLE

    def _begin_recording_locked(self) -> None:
        """Caller must hold self._op_lock."""
        with self._lock:
            if self._state != AppState.IDLE or self._shutdown.is_set():
                return
            self._session_id += 1
            session_id = self._session_id
            tick_stop = threading.Event()
            self._tick_stop = tick_stop

        try:
            self._recorder.start()
        except AudioError as exc:
            self._notify_state(AppState.IDLE)
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text=str(exc),
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error starting recorder")
            self._notify_state(AppState.IDLE)
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text=f"无法启动录音：{exc}",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return

        with self._lock:
            self._state = AppState.RECORDING

        self._hotkey_manager.set_cancel_enabled(True)
        self._notify_state(AppState.RECORDING)
        self._emit_recording_hud_if_active(
            session_id,
            HudEvent(kind="recording", elapsed_s=0.0, level=0.0),
        )

        # Warm up recognizer in parallel while the user is speaking so stop->result is instant.
        threading.Thread(
            target=self._warmup_recognizer,
            name="voiceclip-warmup",
            daemon=True,
        ).start()

        threading.Thread(
            target=self._recording_tick_loop,
            args=(session_id, tick_stop),
            name="voiceclip-tick",
            daemon=True,
        ).start()

    def _warmup_recognizer(self) -> None:
        try:
            self._recognizer.ensure_loaded()
        except Exception:
            logger.warning("Background recognizer warmup failed", exc_info=True)

    def _recording_tick_loop(self, session_id: int, stop_event: threading.Event) -> None:
        while not stop_event.wait(TICK_INTERVAL_S):
            if self._shutdown.is_set():
                return
            with self._lock:
                if self._state != AppState.RECORDING or self._session_id != session_id:
                    return
            elapsed = float(self._recorder.elapsed_seconds())
            level = float(getattr(self._recorder, "current_level", 0.0))
            if elapsed >= self._max_recording_s:
                self._finish_recording(session_id)
                return
            countdown: int | None = None
            if elapsed >= self._warning_start_s:
                countdown = max(1, int(math.ceil(self._max_recording_s - elapsed)))
            self._emit_recording_hud_if_active(
                session_id,
                HudEvent(
                    kind="recording",
                    elapsed_s=elapsed,
                    countdown_s=countdown,
                    level=level,
                ),
            )

    def _finish_recording(self, session_id: int) -> None:
        with self._op_lock:
            with self._lock:
                if self._state != AppState.RECORDING or self._session_id != session_id:
                    return
                self._session_id += 1
                self._tick_stop.set()
                self._state = AppState.TRANSCRIBING

            self._hotkey_manager.set_cancel_enabled(False)
            try:
                recording = self._recorder.stop()
            except Exception as exc:
                logger.exception("Error stopping audio recorder")
                self._set_idle()
                self._emit_hud(
                    HudEvent(
                        kind="error",
                        text=f"结束录音失败：{exc}",
                        auto_hide_ms=ERROR_AUTO_HIDE_MS,
                    )
                )
                return

        self._notify_state(AppState.TRANSCRIBING)

        peak = float(np.max(np.abs(recording.samples))) if recording.samples.size else 0.0
        if (
            recording.duration_s < self._min_recording_s
            or recording.samples.size == 0
            or peak < self._min_peak_amplitude
        ):
            self._set_idle()
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text="未检测到有效语音",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return

        threading.Thread(
            target=self._transcribe_worker,
            args=(recording.samples, recording.sample_rate),
            name="voiceclip-transcribe",
            daemon=True,
        ).start()

    def _transcribe_worker(self, samples: Any, sample_rate: int) -> None:
        try:
            if not getattr(self._recognizer, "is_loaded", True):
                self._emit_hud(HudEvent(kind="loading", text="正在唤醒语音引擎..."))
                self._recognizer.ensure_loaded()
            self._emit_hud(HudEvent(kind="transcribing", text="正在转写..."))
            text = self._recognizer.transcribe(samples, sample_rate)
        except Exception as exc:
            logger.exception("Transcription failed")
            self._set_idle()
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text=f"转写失败：{exc}",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return

        if not text or not text.strip():
            self._set_idle()
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text="未检测到有效语音",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return

        clean = text.strip()
        self._push_history(clean)

        try:
            self._clipboard_setter(clean)
        except ClipboardError:
            logger.warning("Clipboard busy; preserved text in recent history")
            self._set_idle()
            self._emit_hud(
                HudEvent(
                    kind="error",
                    text="剪贴板被占用，可在托盘“最近识别”中复制",
                    auto_hide_ms=ERROR_AUTO_HIDE_MS,
                )
            )
            return

        self._set_idle()
        self._emit_hud(
            HudEvent(
                kind="copied",
                text=clean,
                auto_hide_ms=COPIED_AUTO_HIDE_MS,
            )
        )

    def _start_model_download(self) -> None:
        with self._lock:
            if self._state != AppState.IDLE:
                return
            self._state = AppState.DOWNLOADING

        self._notify_state(AppState.DOWNLOADING)
        self._emit_hud(
            HudEvent(kind="downloading", text="正在下载语音模型...", progress_pct=0)
        )

        def _worker() -> None:
            def _on_progress(pct: int, stage: str) -> None:
                _ = stage
                self._emit_hud(
                    HudEvent(
                        kind="downloading",
                        text=f"正在下载语音模型 {pct}%...",
                        progress_pct=pct,
                    )
                )

            try:
                self._model_manager.ensure_model(on_progress=_on_progress)
            except (ModelDownloadError, Exception) as exc:
                logger.exception("Model download failed")
                self._set_idle()
                self._emit_hud(
                    HudEvent(
                        kind="error",
                        text=f"模型下载失败，按 {self.config.hotkey} 重试",
                        auto_hide_ms=ERROR_AUTO_HIDE_MS,
                    )
                )
                return

            self._set_idle()
            self._emit_hud(
                HudEvent(
                    kind="copied",
                    text=f"语音模型已就绪，按 {self.config.hotkey} 开始说话",
                    auto_hide_ms=READY_AUTO_HIDE_MS,
                )
            )

        threading.Thread(
            target=_worker,
            name="voiceclip-download",
            daemon=True,
        ).start()

    def _push_history(self, text: str) -> None:
        entry = HistoryEntry(text=text, timestamp=time.time())
        with self._lock:
            self._history.insert(0, entry)
            if len(self._history) > MAX_HISTORY:
                del self._history[MAX_HISTORY:]
        self._notify_history()

    def _set_idle(self) -> None:
        with self._lock:
            self._state = AppState.IDLE
        self._notify_state(AppState.IDLE)

    def _emit_hud(self, event: HudEvent) -> None:
        with self._hud_lock:
            try:
                self._on_hud(event)
            except Exception:
                logger.exception("HUD callback raised")

    def _emit_recording_hud_if_active(self, session_id: int, event: HudEvent) -> None:
        with self._hud_lock:
            with self._lock:
                if self._state != AppState.RECORDING or self._session_id != session_id:
                    return
            try:
                self._on_hud(event)
            except Exception:
                logger.exception("HUD callback raised")

    def _notify_state(self, state: AppState) -> None:
        if self._on_state_change is not None:
            try:
                self._on_state_change(state)
            except Exception:
                logger.exception("State change callback raised")

    def _notify_history(self) -> None:
        if self._on_history_change is not None:
            try:
                self._on_history_change(self.history)
            except Exception:
                logger.exception("History change callback raised")
