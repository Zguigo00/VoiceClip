import threading
import time

import numpy as np

from voiceclip.audio import RecordingResult
from voiceclip.config import AppConfig
from voiceclip.controller import MAX_HISTORY, AppState, HudEvent, VoiceClipController
from voiceclip.win32_clipboard import ClipboardError


class FakeModelManager:
    def __init__(self, ready: bool = True, gate: threading.Event | None = None) -> None:
        self._ready = ready
        self.gate = gate
        self.download_calls = 0

    def is_ready(self) -> bool:
        return self._ready

    def ensure_model(self, on_progress=None):
        self.download_calls += 1
        if on_progress:
            on_progress(50, "hf-mirror")
        if self.gate:
            self.gate.wait(timeout=5.0)
        self._ready = True
        if on_progress:
            on_progress(100, "hf-mirror")


class FakeRecognizer:
    def __init__(
        self,
        text: str = "hello 你好。",
        gate: threading.Event | None = None,
        loaded: bool = True,
    ) -> None:
        self.text = text
        self.gate = gate
        self.ensure_calls = 0
        self.idle_timeout = 300.0
        self.is_loaded = loaded

    def ensure_loaded(self) -> None:
        self.ensure_calls += 1
        self.is_loaded = True

    def transcribe(self, samples, sample_rate=16000) -> str:
        if self.gate:
            self.gate.wait(timeout=5.0)
        return self.text

    def set_idle_timeout(self, seconds: float) -> None:
        self.idle_timeout = seconds

    def close(self) -> None:
        pass


class FakeRecorder:
    def __init__(self, duration_s: float = 2.0) -> None:
        self.duration_s = duration_s
        self.is_recording = False
        self.current_level = 0.0
        self.device_name = None
        self.start_calls = 0
        self.cancel_calls = 0
        self._elapsed = 0.0

    def start(self) -> None:
        self.start_calls += 1
        self.is_recording = True

    def stop(self) -> RecordingResult:
        self.is_recording = False
        n = int(16000 * self.duration_s)
        return RecordingResult(np.full(n, 0.1, dtype=np.float32), 16000, self.duration_s)

    def cancel(self) -> None:
        self.cancel_calls += 1
        self.is_recording = False

    def elapsed_seconds(self) -> float:
        return self._elapsed

    def set_device_name(self, name) -> None:
        self.device_name = name


class FakeHotkeyManager:
    def __init__(self, start_ok: bool = True, update_ok: bool = True) -> None:
        self.start_ok = start_ok
        self.update_ok = update_ok
        self.cancel_enabled = False
        self.hotkey = ""

    def start(self, hotkey: str) -> bool:
        self.hotkey = hotkey
        return self.start_ok

    def update_hotkey(self, hotkey: str) -> bool:
        if self.update_ok:
            self.hotkey = hotkey
        return self.update_ok

    def set_cancel_enabled(self, enabled: bool) -> None:
        self.cancel_enabled = enabled

    def stop(self) -> None:
        pass


def _wait_until(pred, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_toggle_happy_path_copies_text_records_history_and_warms_model() -> None:
    clipboard: list[str] = []
    hud: list[HudEvent] = []
    rec = FakeRecognizer("下午三点开 sync meeting。")
    recorder = FakeRecorder(duration_s=1.5)
    hotkeys = FakeHotkeyManager()
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=rec,
        recorder=recorder,
        clipboard_setter=clipboard.append,
        hotkey_manager=hotkeys,
        on_hud=hud.append,
    )
    assert ctrl.start() is True
    ctrl.toggle_recording()
    assert ctrl.state == AppState.RECORDING
    assert hotkeys.cancel_enabled is True
    assert _wait_until(lambda: rec.ensure_calls >= 1)

    ctrl.toggle_recording()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE and len(clipboard) == 1)
    assert clipboard == ["下午三点开 sync meeting。"]
    assert hotkeys.cancel_enabled is False
    assert [h.text for h in ctrl.history] == ["下午三点开 sync meeting。"]
    assert any(e.kind == "copied" and e.auto_hide_ms == 2500 for e in hud)
    ctrl.shutdown()


def test_short_or_empty_recording_does_not_overwrite_clipboard() -> None:
    clipboard = ["keep-me"]
    hud: list[HudEvent] = []
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("should-not-run"),
        recorder=FakeRecorder(duration_s=0.15),
        clipboard_setter=clipboard.append,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud.append,
    )
    ctrl.toggle_recording()
    ctrl.toggle_recording()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE and any(e.kind == "error" for e in hud))
    assert clipboard == ["keep-me"]
    assert ctrl.history == []
    ctrl.shutdown()

    hud2: list[HudEvent] = []
    ctrl2 = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer(""),
        recorder=FakeRecorder(duration_s=1.0),
        clipboard_setter=clipboard.append,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud2.append,
    )
    ctrl2.toggle_recording()
    ctrl2.toggle_recording()
    assert _wait_until(lambda: ctrl2.state == AppState.IDLE and any(e.kind == "error" for e in hud2))
    assert clipboard == ["keep-me"]
    ctrl2.shutdown()


def test_cancel_recording_discards_without_modifying_clipboard() -> None:
    clipboard = ["original"]
    hud: list[HudEvent] = []
    hotkeys = FakeHotkeyManager()
    recorder = FakeRecorder()
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("ignored"),
        recorder=recorder,
        clipboard_setter=clipboard.append,
        hotkey_manager=hotkeys,
        on_hud=hud.append,
    )
    ctrl.toggle_recording()
    ctrl.cancel_recording()
    assert ctrl.state == AppState.IDLE
    assert recorder.cancel_calls == 1
    assert hotkeys.cancel_enabled is False
    assert clipboard == ["original"]
    assert hud[-1].kind == "hidden"
    ctrl.shutdown()


def test_auto_stops_at_max_recording_duration_with_countdown_warning() -> None:
    clipboard: list[str] = []
    hud: list[HudEvent] = []
    recorder = FakeRecorder(duration_s=1.0)
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("自动结束成功。"),
        recorder=recorder,
        clipboard_setter=clipboard.append,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud.append,
        max_recording_s=0.18,
        warning_start_s=0.08,
        min_recording_s=0.05,
    )
    ctrl.toggle_recording()
    recorder._elapsed = 0.12
    assert _wait_until(lambda: any(e.kind == "recording" and e.countdown_s is not None for e in hud))
    recorder._elapsed = 0.20
    assert _wait_until(lambda: ctrl.state == AppState.IDLE and clipboard == ["自动结束成功。"])
    ctrl.shutdown()


def test_hotkey_ignored_during_transcribing_and_downloading() -> None:
    gate = threading.Event()
    recorder = FakeRecorder(duration_s=1.0)
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("done", gate=gate),
        recorder=recorder,
        clipboard_setter=lambda t: None,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=lambda e: None,
    )
    ctrl.toggle_recording()
    ctrl.toggle_recording()
    assert _wait_until(lambda: ctrl.state == AppState.TRANSCRIBING)
    ctrl.toggle_recording()
    assert recorder.start_calls == 1
    gate.set()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE)
    ctrl.shutdown()

    dl_gate = threading.Event()
    mm = FakeModelManager(ready=False, gate=dl_gate)
    rec2 = FakeRecorder()
    ctrl2 = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=mm,
        recognizer=FakeRecognizer(),
        recorder=rec2,
        clipboard_setter=lambda t: None,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=lambda e: None,
    )
    ctrl2.start()
    assert _wait_until(lambda: ctrl2.state == AppState.DOWNLOADING)
    ctrl2.toggle_recording()
    assert rec2.start_calls == 0
    assert mm.download_calls == 1
    dl_gate.set()
    assert _wait_until(lambda: ctrl2.state == AppState.IDLE)
    ctrl2.shutdown()


def test_clipboard_failure_keeps_text_in_history_and_shows_error() -> None:
    hud: list[HudEvent] = []

    def fail_clip(text: str) -> None:
        raise ClipboardError("locked")

    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("保留这条记录。"),
        recorder=FakeRecorder(duration_s=1.0),
        clipboard_setter=fail_clip,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud.append,
    )
    ctrl.toggle_recording()
    ctrl.toggle_recording()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE and any(e.kind == "error" for e in hud))
    assert [h.text for h in ctrl.history] == ["保留这条记录。"]
    ctrl.shutdown()


def test_history_caps_at_10_and_apply_settings_handles_hotkey_conflict() -> None:
    saved: list[AppConfig] = []
    copied: list[str] = []
    rec = FakeRecognizer("item-0")
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=saved.append,
        model_manager=FakeModelManager(ready=True),
        recognizer=rec,
        recorder=FakeRecorder(duration_s=1.0),
        clipboard_setter=copied.append,
        hotkey_manager=FakeHotkeyManager(update_ok=False),
        on_hud=lambda e: None,
    )
    for i in range(12):
        rec.text = f"item-{i}"
        ctrl.toggle_recording()
        ctrl.toggle_recording()
        assert _wait_until(lambda n=i + 1: ctrl.state == AppState.IDLE and len(copied) == n)
    assert len(ctrl.history) == MAX_HISTORY
    assert ctrl.history[0].text == "item-11"
    copied.clear()
    assert ctrl.copy_history_item(0) is True
    assert copied == ["item-11"]

    ok, msg = ctrl.apply_settings(AppConfig(hotkey="Ctrl+Alt+X"))
    assert ok is False
    assert "占用" in msg
    assert saved == []
    ctrl.shutdown()


def test_rapid_double_tap_during_recorder_start_does_not_leak_stream() -> None:
    start_entered = threading.Event()
    release_start = threading.Event()
    hud: list[HudEvent] = []

    class SlowStartRecorder(FakeRecorder):
        def start(self) -> None:
            start_entered.set()
            release_start.wait(timeout=3.0)
            super().start()

    rec = SlowStartRecorder(duration_s=1.0)
    hotkeys = FakeHotkeyManager()
    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("hello"),
        recorder=rec,
        clipboard_setter=lambda t: None,
        hotkey_manager=hotkeys,
        on_hud=hud.append,
    )

    t1 = threading.Thread(target=ctrl.toggle_recording)
    t1.start()
    assert start_entered.wait(timeout=2.0)

    # Immediate cancel (e.g. Esc / double-tap) arrives while recorder.start() is still opening PortAudio
    t2 = threading.Thread(target=ctrl.cancel_recording)
    t2.start()
    time.sleep(0.05)
    release_start.set()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)

    assert ctrl.state == AppState.IDLE
    assert rec.is_recording is False
    assert hotkeys.cancel_enabled is False
    ctrl.shutdown()


def test_silent_audio_does_not_transcribe_or_overwrite_clipboard() -> None:
    clipboard = ["preserve-existing"]
    hud: list[HudEvent] = []
    transcribe_calls = {"count": 0}

    class CountingRecognizer(FakeRecognizer):
        def transcribe(self, samples, sample_rate=16000) -> str:
            transcribe_calls["count"] += 1
            return "그."

    class SilentRecorder(FakeRecorder):
        def stop(self) -> RecordingResult:
            self.is_recording = False
            return RecordingResult(np.zeros(16000, dtype=np.float32), 16000, 1.0)

    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=CountingRecognizer(),
        recorder=SilentRecorder(duration_s=1.0),
        clipboard_setter=clipboard.append,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud.append,
    )
    ctrl.toggle_recording()
    ctrl.toggle_recording()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE and any(e.kind == "error" for e in hud))
    assert transcribe_calls["count"] == 0
    assert clipboard == ["preserve-existing"]
    assert ctrl.history == []
    ctrl.shutdown()


def test_tick_event_cannot_overwrite_hidden_hud_after_cancel() -> None:
    hud: list[HudEvent] = []
    tick_in_elapsed = threading.Event()
    release_elapsed = threading.Event()
    calls = {"n": 0}

    class StallingElapsedRecorder(FakeRecorder):
        def elapsed_seconds(self) -> float:
            calls["n"] += 1
            if calls["n"] == 1:
                tick_in_elapsed.set()
                release_elapsed.wait(timeout=3.0)
            return 0.5

    ctrl = VoiceClipController(
        config=AppConfig(),
        config_saver=lambda c: None,
        model_manager=FakeModelManager(ready=True),
        recognizer=FakeRecognizer("ok"),
        recorder=StallingElapsedRecorder(),
        clipboard_setter=lambda t: None,
        hotkey_manager=FakeHotkeyManager(),
        on_hud=hud.append,
    )
    ctrl.toggle_recording()
    assert tick_in_elapsed.wait(timeout=2.0)
    ctrl.cancel_recording()
    release_elapsed.set()
    time.sleep(0.08)
    assert hud[-1].kind == "hidden"
    ctrl.shutdown()


def test_apply_settings_rolls_back_on_save_failure_and_retries_conflicted_hotkey() -> None:
    class FailingSaveHotkey(FakeHotkeyManager):
        def __init__(self) -> None:
            super().__init__(start_ok=False, update_ok=True)
            self.is_registered = False
            self.update_calls: list[str] = []

        def update_hotkey(self, hotkey: str) -> bool:
            self.update_calls.append(hotkey)
            self.hotkey = hotkey
            self.is_registered = True
            return True

    def broken_saver(_cfg: AppConfig) -> None:
        raise OSError("disk full")

    hotkeys = FailingSaveHotkey()
    recorder = FakeRecorder()
    recognizer = FakeRecognizer()
    autostart_history: list[bool] = []
    ctrl = VoiceClipController(
        config=AppConfig(hotkey="Alt+Space", mic_device="OldMic", idle_unload_minutes=5, autostart=False),
        config_saver=broken_saver,
        model_manager=FakeModelManager(ready=True),
        recognizer=recognizer,
        recorder=recorder,
        clipboard_setter=lambda t: None,
        hotkey_manager=hotkeys,
        on_hud=lambda e: None,
        autostart_setter=autostart_history.append,
    )
    # 1. Partial failure during save must roll back hotkey, recorder, recognizer, and autostart
    ok, _msg = ctrl.apply_settings(
        AppConfig(hotkey="F8", mic_device="NewMic", idle_unload_minutes=10, autostart=True)
    )
    assert ok is False
    assert hotkeys.hotkey == "Alt+Space"
    assert recorder.device_name == "OldMic"
    assert recognizer.idle_timeout == 300.0
    assert autostart_history == [True, False]
    assert ctrl.config.hotkey == "Alt+Space"

    # 2. When startup hotkey conflicted (is_registered=False), saving same hotkey retries registration
    hotkeys.is_registered = False
    hotkeys.update_calls.clear()
    ctrl._config_saver = lambda _c: None
    ok2, msg2 = ctrl.apply_settings(AppConfig(hotkey="Alt+Space", mic_device="OldMic", idle_unload_minutes=5, autostart=False))
    assert ok2 is True and msg2 == ""
    assert hotkeys.update_calls == ["Alt+Space"]
    assert hotkeys.is_registered is True
    ctrl.shutdown()

