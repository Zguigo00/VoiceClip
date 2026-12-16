# VoiceClip Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build VoiceClip, a lightweight offline Windows system-tray speech-to-text clipboard utility for mixed Chinese/English utterances (≤30s) powered by `sherpa-onnx` and quantized `SenseVoice-Small (int8)`.

**Architecture:** Single-instance Python 3.11 (`uv`) desktop utility running silently via `pythonw.exe` with `tkinter` on the main UI thread (rendering a non-focus-stealing topmost floating pill HUD via Win32 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` and a minimal Settings dialog), `pystray` detached for the system tray, a dedicated Win32 `RegisterHotKey` message thread (zero keyboard hooks, zero admin privileges), in-memory `sounddevice` capture, and a thread-safe `SenseVoiceRecognizer` with parallel background warm-up and 5-minute idle auto-unload.

**Tech Stack:** Python 3.11 (`uv`), `sherpa-onnx`, `sounddevice`, `numpy`, `pystray`, `Pillow`, stdlib `ctypes` (Win32 APIs), `winreg`, `tkinter`, `urllib.request`, `tarfile`, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-16-voice-clip-design.md`

## Global Constraints

- Target platform: Windows 10/11 (`x86_64`), Python 3.11.9 + `uv`, project directory `C:\Users\Zguigo\.gemini\antigravity\scratch\voice-clip`.
- Zero heavy dependencies: no Electron, no browser engine, no PyTorch/CUDA, no extra VAD model; pure single-model `SenseVoice-Small (int8)` pipeline (`use_itn=True`, `language=""`).
- Zero admin privileges: global hotkeys must use Win32 `RegisterHotKey` / `UnregisterHotKey` (no `WH_KEYBOARD_LL` keyboard hooks); autostart uses `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
- Zero console window on normal launch (`pythonw.exe` via `launch.vbs`); single-instance protection via Win32 `CreateMutexW`.
- Data/model/log path: `%LOCALAPPDATA%\VoiceClip\` with `VOICECLIP_DATA_DIR` environment variable override; audio stays strictly in memory (no temp `.wav` files).
- Recording rules: Toggle mode (`Alt+Space` default, configurable); dynamic `Esc` cancel only while recording; 30-second hard cap with countdown hint starting at 25 seconds; recordings `< 0.3s` or empty transcripts must never overwrite existing clipboard content.
- Idle memory target: background model load during recording + configurable idle auto-unload (default 5 minutes, `0` = never unload) calling `gc.collect()` to release recognizer memory.
- Transcript history: max 10 entries in memory only (cleared on exit, never persisted to disk).
- Floating HUD pill: bottom-center above taskbar, must never steal input focus (`WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`); auto-hide 2.5s on copy, 3.5s on error/empty.

## Review Focus

- **Windows clipboard lock contention (`OpenClipboard` briefly fails while another app inspects clipboard):** `set_clipboard_text` must retry up to 5 times (~30ms apart) before raising `ClipboardError`, and if clipboard write still fails, the controller must keep the text in recent history and show an error HUD instead of dropping the text. (Pinned in Task 2 & Task 6.)
- **Microphone rejects 16kHz capture (only supports 44.1kHz or 48kHz):** `AudioRecorder.start()` must fall back to the device's `default_samplerate` and resample cleanly to 16000Hz `float32` on `stop()`. (Pinned in Task 3.)
- **Idle auto-unload timer fires during an active decode:** `SenseVoiceRecognizer.unload()` must defer/return `False` while `transcribe()` holds the active flag so it never frees the ONNX session mid-inference. (Pinned in Task 5.)
- **Rapid hotkey double-tap or hotkey pressed while transcribing/downloading:** `VoiceClipController.toggle_recording()` must ignore triggers during `DOWNLOADING` and `TRANSCRIBING` so streams or downloads never overlap. (Pinned in Task 6.)
- **Corrupt `config.json` or unplugged saved microphone:** `load_config()` must recover gracefully to defaults on invalid JSON, and `AudioRecorder.start()` must fall back to the system default microphone if the saved device name is no longer present. (Pinned in Task 1 & Task 3.)

---

## File Structure

- `pyproject.toml` — Project metadata, runtime dependencies (`sherpa-onnx`, `sounddevice`, `numpy`, `pystray`, `Pillow`), dev dependency (`pytest`), pytest config.
- `src/voiceclip/__init__.py` — Package version metadata.
- `src/voiceclip/config.py` — `AppConfig`, data/model/config/log path resolution (`VOICECLIP_DATA_DIR` override), JSON load/save with corrupt-file recovery, rotating file logging setup.
- `src/voiceclip/win32_system.py` — `SingleInstanceMutex` (`CreateMutexW`), HKCU `Run` autostart read/write, silent `pythonw.exe` command builder, native Win32 info message box.
- `src/voiceclip/win32_clipboard.py` — Win32 `CF_UNICODETEXT` clipboard read/write with retry on `OpenClipboard` contention.
- `src/voiceclip/win32_hotkey.py` — Hotkey string parser (`Alt+Space`, `Ctrl+Shift+Space`, `F2`, etc.) and dedicated Win32 `RegisterHotKey` message-loop thread with dynamic `Esc` registration.
- `src/voiceclip/audio.py` — In-memory `AudioRecorder` (16kHz mono float32, native-rate fallback + numpy resampling, RMS level callback, device listing & missing-device fallback).
- `src/voiceclip/model_manager.py` — SenseVoice-Small int8 presence/integrity check and atomic temp-dir downloader with mirror fallback (`hf-mirror` -> `huggingface` -> GitHub `.tar.bz2`) and single-flight concurrency guard.
- `src/voiceclip/recognizer.py` — `SenseVoiceRecognizer` wrapping `sherpa-onnx` (`use_itn=True`, `language=""`), `<|...|>` tag cleaning, thread-safe lazy loading, and safe idle auto-unload.
- `src/voiceclip/controller.py` — `VoiceClipController` state machine (`IDLE`/`DOWNLOADING`/`RECORDING`/`TRANSCRIBING`), parallel warm-up, 25s warning / 30s auto-stop, `<0.3s`/empty clipboard protection, 10-item in-memory history, settings updates.
- `src/voiceclip/ui_hud.py` — `UiHost` single Tk main-thread runner, thread-safe event queue, non-focus-stealing bottom-center floating pill (`WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`), clickable Stop/Cancel.
- `src/voiceclip/ui_settings.py` — Minimal `tkinter` Settings window (hotkey, mic device, idle unload minutes, autostart, inline conflict errors).
- `src/voiceclip/tray.py` — `pystray` detached tray icon with Pillow-rendered idle/recording icons, left-click toggle, dynamic recent-10 history submenu, settings, open data dir, quit.
- `src/voiceclip/__main__.py` — Application entrypoint wiring single-instance guard, logging, controller, HUD, tray, and graceful shutdown.
- `launch.vbs` / `launch.cmd` — Silent (`pythonw.exe`) and debug (`python.exe`) Windows launchers.
- `README.md` — Short user guide (launch, shortcuts, model path, troubleshooting).
- `tests/` — Unit, component integration, and real-model E2E test suites mirroring each module.

---

### Task 1: Project Scaffolding, Config, Data Paths, and Logging

**Files:**
- Create: `pyproject.toml`
- Create: `src/voiceclip/__init__.py`
- Create: `src/voiceclip/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: none
- Produces:
  - `AppConfig(hotkey: str = "Alt+Space", mic_device: str | None = None, idle_unload_minutes: int = 5, autostart: bool = False)`
  - `get_data_dir() -> Path`
  - `get_models_dir(data_dir: Path | None = None) -> Path`
  - `get_config_path(data_dir: Path | None = None) -> Path`
  - `get_log_path(data_dir: Path | None = None) -> Path`
  - `load_config(path: Path | None = None) -> AppConfig`
  - `save_config(cfg: AppConfig, path: Path | None = None) -> None`
  - `setup_logging(log_path: Path | None = None) -> logging.Logger`

- [ ] **Step 1: Create `pyproject.toml` and `src/voiceclip/__init__.py`, then sync the `uv` environment**

Create `pyproject.toml` using `hatchling` or `setuptools` src-layout (`package-dir = {"" = "src"}`) with `requires-python = ">=3.11"`, dependencies `["sherpa-onnx>=1.10.0", "sounddevice>=0.4.6", "numpy>=1.24.0", "pystray>=0.19.5", "Pillow>=10.0.0"]`, and optional dev group `["pytest>=8.0.0"]`. Create `src/voiceclip/__init__.py` exporting `__version__ = "0.1.0"`. Run `uv sync --extra dev` to create `.venv` and install dependencies.

Run: `uv sync --extra dev`
Expected: `.venv` created and `sherpa-onnx`, `sounddevice`, `numpy`, `pystray`, `Pillow`, `pytest` installed with exit code 0.

- [ ] **Step 2: Write the failing tests in `tests/test_config.py`**

```python
from pathlib import Path
from voiceclip.config import (
    AppConfig,
    get_config_path,
    get_data_dir,
    get_log_path,
    get_models_dir,
    load_config,
    save_config,
    setup_logging,
)


def test_data_dir_respects_env_override(tmp_path: Path, monkeypatch) -> None:
    override = tmp_path / "custom-data"
    monkeypatch.setenv("VOICECLIP_DATA_DIR", str(override))
    assert get_data_dir() == override
    assert get_models_dir() == override / "models" / "sense-voice-int8"
    assert get_config_path() == override / "config.json"
    assert get_log_path() == override / "voiceclip.log"


def test_load_config_returns_defaults_when_missing(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "config.json")
    assert cfg == AppConfig(
        hotkey="Alt+Space",
        mic_device=None,
        idle_unload_minutes=5,
        autostart=False,
    )


def test_save_and_load_config_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "config.json"
    original = AppConfig(
        hotkey="Ctrl+Shift+Space",
        mic_device="USB Microphone",
        idle_unload_minutes=10,
        autostart=True,
    )
    save_config(original, path)
    assert load_config(path) == original


def test_load_config_recovers_from_corrupt_json(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{corrupt json", encoding="utf-8")
    cfg = load_config(path)
    assert cfg == AppConfig()


def test_load_config_ignores_unknown_and_clamps_negative_idle(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        '{"hotkey": "F2", "idle_unload_minutes": -3, "extra_field": 123}',
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.hotkey == "F2"
    assert cfg.idle_unload_minutes == 0


def test_setup_logging_creates_rotating_log_file(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "voiceclip.log"
    logger = setup_logging(log_file)
    logger.info("hello-voiceclip")
    for h in logger.handlers:
        h.flush()
    assert log_file.exists()
    assert "hello-voiceclip" in log_file.read_text(encoding="utf-8")
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'voiceclip.config'`

- [ ] **Step 4: Implement `src/voiceclip/config.py`**

Implement `AppConfig` dataclass, path helpers (`VOICECLIP_DATA_DIR` fallback to `LOCALAPPDATA/VoiceClip` fallback to `Path.home() / "AppData" / "Local" / "VoiceClip"`), atomic JSON `save_config` (write `.tmp` then `os.replace`), resilient `load_config` (defaults on missing/corrupt/non-dict JSON, clamps `idle_unload_minutes < 0` to `0`, rejects empty hotkey back to `"Alt+Space"`), and `setup_logging` using `RotatingFileHandler` (`maxBytes=1_000_000`, `backupCount=3`, UTF-8, clearing duplicate handlers on re-init).

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_config.py -v`
Expected: 6 passed.

- [ ] **Step 6: Commit**

```powershell
git add pyproject.toml uv.lock src/voiceclip/__init__.py src/voiceclip/config.py tests/test_config.py docs/
git commit -m "feat: scaffold project, config persistence, and logging"
```

---

### Task 2: Windows OS Primitives (Single-Instance Mutex, Autostart, Clipboard, Global Hotkey)

**Files:**
- Create: `src/voiceclip/win32_system.py`
- Create: `src/voiceclip/win32_clipboard.py`
- Create: `src/voiceclip/win32_hotkey.py`
- Test: `tests/test_win32_system.py`
- Test: `tests/test_win32_clipboard.py`
- Test: `tests/test_win32_hotkey.py`

**Interfaces:**
- Consumes: none (stdlib `ctypes`, `winreg`, `threading`, `time`)
- Produces:
  - `voiceclip.win32_system`:
    - `SingleInstanceMutex(name: str = "Local\\VoiceClipSingleInstanceMutex")` with `acquire() -> bool`, `release() -> None`, context manager
    - `build_autostart_command(pythonw_path: Path, project_root: Path) -> str`
    - `set_autostart(enabled: bool, command: str | None = None, reg_subkey: str = r"Software\Microsoft\Windows\CurrentVersion\Run", value_name: str = "VoiceClip") -> None`
    - `get_autostart(reg_subkey: str = r"Software\Microsoft\Windows\CurrentVersion\Run", value_name: str = "VoiceClip") -> bool`
    - `show_info_box(title: str, message: str) -> None`
  - `voiceclip.win32_clipboard`:
    - `ClipboardError(RuntimeError)`
    - `set_clipboard_text(text: str, retries: int = 5, retry_delay_s: float = 0.03) -> None`
    - `get_clipboard_text(retries: int = 5, retry_delay_s: float = 0.03) -> str`
  - `voiceclip.win32_hotkey`:
    - `HotkeySpec(modifiers: int, vk: int, canonical: str)`
    - `parse_hotkey(hotkey: str) -> HotkeySpec`
    - `HotkeyManager(on_toggle: Callable[[], None], on_cancel: Callable[[], None])` with `start(hotkey: str) -> bool`, `update_hotkey(hotkey: str) -> bool`, `set_cancel_enabled(enabled: bool) -> None`, `stop() -> None`, property `is_registered: bool`

- [ ] **Step 1: Write failing tests for system primitives, clipboard, and hotkeys**

In `tests/test_win32_system.py`:
```python
import uuid
from pathlib import Path
from voiceclip.win32_system import (
    SingleInstanceMutex,
    build_autostart_command,
    get_autostart,
    set_autostart,
)


def test_single_instance_mutex_blocks_second_acquire_until_released() -> None:
    name = f"Local\\VoiceClipTest_{uuid.uuid4().hex}"
    m1 = SingleInstanceMutex(name)
    m2 = SingleInstanceMutex(name)
    try:
        assert m1.acquire() is True
        assert m2.acquire() is False
        m1.release()
        assert m2.acquire() is True
    finally:
        m1.release()
        m2.release()


def test_autostart_registry_roundtrip_uses_isolated_value() -> None:
    value_name = f"VoiceClipTest_{uuid.uuid4().hex}"
    cmd = build_autostart_command(Path(r"C:\venv\pythonw.exe"), Path(r"C:\voice-clip"))
    assert "pythonw.exe" in cmd and "launch.vbs" not in cmd
    try:
        assert get_autostart(value_name=value_name) is False
        set_autostart(True, command=cmd, value_name=value_name)
        assert get_autostart(value_name=value_name) is True
        set_autostart(False, value_name=value_name)
        assert get_autostart(value_name=value_name) is False
    finally:
        set_autostart(False, value_name=value_name)
```

In `tests/test_win32_clipboard.py`:
```python
import pytest
from voiceclip import win32_clipboard
from voiceclip.win32_clipboard import ClipboardError, get_clipboard_text, set_clipboard_text


def test_clipboard_roundtrip_mixed_chinese_english() -> None:
    sample = "下午三点开个 sync meeting，别忘了 PR review！"
    previous = ""
    try:
        previous = get_clipboard_text()
    except ClipboardError:
        pass
    try:
        set_clipboard_text(sample)
        assert get_clipboard_text() == sample
    finally:
        try:
            set_clipboard_text(previous)
        except ClipboardError:
            pass


def test_set_clipboard_retries_when_initially_locked(monkeypatch) -> None:
    attempts = {"count": 0}
    real_open = win32_clipboard._open_clipboard

    def flaky_open() -> bool:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return False
        return real_open()

    monkeypatch.setattr(win32_clipboard, "_open_clipboard", flaky_open)
    set_clipboard_text("retry-ok", retries=5, retry_delay_s=0.005)
    assert attempts["count"] == 3
    assert get_clipboard_text() == "retry-ok"


def test_set_clipboard_raises_when_permanently_locked(monkeypatch) -> None:
    monkeypatch.setattr(win32_clipboard, "_open_clipboard", lambda: False)
    with pytest.raises(ClipboardError):
        set_clipboard_text("fail", retries=2, retry_delay_s=0.001)
```

In `tests/test_win32_hotkey.py`:
```python
import threading
import pytest
from voiceclip.win32_hotkey import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, HotkeyManager, parse_hotkey


def test_parse_hotkey_variants() -> None:
    spec = parse_hotkey("alt + space")
    assert spec.modifiers == (MOD_ALT | MOD_NOREPEAT)
    assert spec.vk == 0x20
    assert spec.canonical == "Alt+Space"

    spec2 = parse_hotkey("Ctrl+Shift+F9")
    assert spec2.modifiers == (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT)
    assert spec2.vk == 0x78
    assert spec2.canonical == "Ctrl+Shift+F9"

    spec3 = parse_hotkey("F8")
    assert spec3.modifiers == MOD_NOREPEAT
    assert spec3.vk == 0x77
    assert spec3.canonical == "F8"


@pytest.mark.parametrize("bad", ["", "Alt", "Ctrl+Shift", "Alt+UnknownKey", "Win+Ctrl"])
def test_parse_hotkey_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_hotkey_manager_registers_updates_and_detects_conflict() -> None:
    # Use uncommon F11/F12 combo to avoid conflicting with desktop apps
    toggled = threading.Event()
    cancelled = threading.Event()
    m1 = HotkeyManager(on_toggle=toggled.set, on_cancel=cancelled.set)
    m2 = HotkeyManager(on_toggle=lambda: None, on_cancel=lambda: None)
    try:
        assert m1.start("Ctrl+Alt+Shift+F11") is True
        assert m1.is_registered is True
        # Second manager registering identical hotkey must report conflict cleanly (False)
        assert m2.start("Ctrl+Alt+Shift+F11") is False
        assert m2.is_registered is False
        # Dynamic Esc toggle while active must not crash
        m1.set_cancel_enabled(True)
        m1.set_cancel_enabled(False)
        # Update to another unused hotkey succeeds
        assert m1.update_hotkey("Ctrl+Alt+Shift+F12") is True
    finally:
        m2.stop()
        m1.stop()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_win32_system.py tests/test_win32_clipboard.py tests/test_win32_hotkey.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `win32_system.py`, `win32_clipboard.py`, and `win32_hotkey.py`**

- `win32_system.py`:
  - `SingleInstanceMutex`: calls `kernel32.CreateMutexW(None, False, name)` with `use_last_error=True`; if `ctypes.get_last_error() == 183` (`ERROR_ALREADY_EXISTS`), closes handle and returns `False`; keeps handle open until `release()` calls `CloseHandle`.
  - `build_autostart_command(pythonw_path, project_root)`: returns `f'"{pythonw_path}" -m voiceclip'` (or sets `PYTHONPATH`/installed venv entrypoint — since `.venv` has `voiceclip` installed editable/standard, `"{pythonw_path}" -m voiceclip` runs cleanly with zero console window from any working directory!).
  - `set_autostart` / `get_autostart`: uses `winreg.HKEY_CURRENT_USER` + `winreg.CreateKey` / `SetValueEx` / `DeleteValue` (ignoring `FileNotFoundError` when disabling).
  - `show_info_box`: calls `user32.MessageBoxW(0, message, title, 0x40)`.
- `win32_clipboard.py`:
  - Explicitly set `argtypes` / `restype` for 64-bit pointer safety (`ctypes.c_void_p`, `ctypes.c_size_t` for `GlobalAlloc`, `GlobalLock`, `GlobalUnlock`, `GlobalFree`, `SetClipboardData`, `GetClipboardData`, `OpenClipboard`, `EmptyClipboard`, `CloseClipboard`) — critical on 64-bit Windows so handles are never truncated to 32-bit!
  - `_open_clipboard()` wraps `user32.OpenClipboard(None)`. Retry loop sleeps `retry_delay_s` on failure; allocates `GMEM_MOVEABLE` (0x0002) UTF-16LE NUL-terminated buffer; frees handle ONLY if `SetClipboardData` fails (OS owns handle on success).
- `win32_hotkey.py`:
  - Support modifiers `Ctrl`/`Control`, `Alt`, `Shift`, `Win`, plus `MOD_NOREPEAT` (0x4000); keys `A`-`Z`, `0`-`9`, `F1`-`F12`, `Space`, `Tab`, `Enter`, `Backspace`, `Insert`, `Delete`, `Home`, `End`, `PageUp`, `PageDown`, `Up`, `Down`, `Left`, `Right`, `` ` `` / `Backquote`.
  - `HotkeyManager` runs a daemon thread with Win32 message queue (`PeekMessageW` once to force queue creation before signaling ready, then `GetMessageW` loop). Custom `WM_APP + 1` (update toggle hotkey), `WM_APP + 2` (set Esc cancel on/off), and `WM_QUIT` allow thread-safe synchronous RPC via `threading.Event` + result slot so `RegisterHotKey`/`UnregisterHotKey` always execute on the owning Win32 thread! Invoke `on_toggle` / `on_cancel` on `WM_HOTKEY` (dispatched onto a worker or fast non-blocking callback so the message loop never blocks).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_win32_system.py tests/test_win32_clipboard.py tests/test_win32_hotkey.py -v`
Expected: All tests in the 3 files PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/win32_system.py src/voiceclip/win32_clipboard.py src/voiceclip/win32_hotkey.py tests/test_win32_system.py tests/test_win32_clipboard.py tests/test_win32_hotkey.py
git commit -m "feat: add Win32 mutex, autostart, clipboard, and RegisterHotKey primitives"
```

---

### Task 3: In-Memory Audio Recorder with Resampling & 30s Cap

**Files:**
- Create: `src/voiceclip/audio.py`
- Test: `tests/test_audio.py`

**Interfaces:**
- Consumes: `numpy`, `sounddevice`
- Produces:
  - `TARGET_SAMPLE_RATE = 16000`
  - `MAX_RECORDING_SECONDS = 30.0`
  - `MIN_RECORDING_SECONDS = 0.3`
  - `AudioDevice(index: int, name: str, default_samplerate: float)`
  - `RecordingResult(samples: np.ndarray, sample_rate: int, duration_s: float)`
  - `AudioError(RuntimeError)`
  - `list_input_devices(device_query: Callable | None = None) -> list[AudioDevice]`
  - `resample_to_16k(samples: np.ndarray, orig_sr: int) -> np.ndarray`
  - `AudioRecorder(device_name: str | None = None, on_level: Callable[[float], None] | None = None, stream_factory: Callable | None = None, device_query: Callable | None = None)` with `start() -> None`, `stop() -> RecordingResult`, `cancel() -> None`, `elapsed_seconds() -> float`, `is_recording: bool`, `current_level: float`, `set_device_name(device_name: str | None) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_audio.py`**

```python
import numpy as np
import pytest
from voiceclip.audio import (
    TARGET_SAMPLE_RATE,
    AudioError,
    AudioRecorder,
    resample_to_16k,
)


class FakeStream:
    def __init__(self, samplerate: int, callback) -> None:
        self.samplerate = samplerate
        self.callback = callback
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True

    def push(self, data: np.ndarray) -> None:
        self.callback(data.reshape(-1, 1), len(data), None, None)


def test_resample_to_16k_converts_48k_to_16k_float32() -> None:
    t = np.linspace(0, 1.0, 48000, endpoint=False, dtype=np.float32)
    sine = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    out = resample_to_16k(sine, 48000)
    assert out.dtype == np.float32
    assert len(out) == 16000
    assert np.max(np.abs(out)) > 0.9


def test_recorder_falls_back_to_native_rate_and_resamples_to_16k() -> None:
    opened_rates: list[int] = []
    holder: dict[str, FakeStream] = {}

    def fake_devices():
        return [{"name": "USB Headset", "max_input_channels": 1, "default_samplerate": 48000.0}]

    def fake_stream_factory(*, samplerate, channels, dtype, device, callback):
        opened_rates.append(int(samplerate))
        if int(samplerate) == 16000:
            raise RuntimeError("Invalid sample rate")
        s = FakeStream(int(samplerate), callback)
        holder["stream"] = s
        return s

    levels: list[float] = []
    rec = AudioRecorder(
        device_name="USB Headset",
        on_level=levels.append,
        stream_factory=fake_stream_factory,
        device_query=fake_devices,
    )
    rec.start()
    assert opened_rates == [16000, 48000]
    holder["stream"].push(np.full(24000, 0.25, dtype=np.float32))
    assert rec.current_level > 0.2
    res = rec.stop()
    assert rec.current_level == 0.0
    assert res.sample_rate == TARGET_SAMPLE_RATE
    assert len(res.samples) == 8000
    assert pytest.approx(res.duration_s, abs=0.05) == 0.5
    assert levels and levels[0] > 0.2


def test_recorder_falls_back_to_default_device_when_saved_missing() -> None:
    used_devices: list[int | None] = []

    def fake_devices():
        return [{"name": "Built-in Mic", "max_input_channels": 1, "default_samplerate": 16000.0}]

    def fake_stream_factory(*, samplerate, channels, dtype, device, callback):
        used_devices.append(device)
        return FakeStream(int(samplerate), callback)

    rec = AudioRecorder(
        device_name="Unplugged USB Mic",
        stream_factory=fake_stream_factory,
        device_query=fake_devices,
    )
    rec.start()
    assert used_devices == [None]
    rec.cancel()
    assert rec.is_recording is False


def test_recorder_raises_audio_error_when_no_stream_opens() -> None:
    def failing_factory(**kwargs):
        raise RuntimeError("No input device")

    rec = AudioRecorder(stream_factory=failing_factory, device_query=lambda: [])
    with pytest.raises(AudioError):
        rec.start()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_audio.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'voiceclip.audio'`

- [ ] **Step 3: Implement `src/voiceclip/audio.py`**

Implement `resample_to_16k` using `np.interp` onto `round(len(samples) * 16000 / orig_sr)` points (returning 1D `np.float32`, fast pass-through when `orig_sr == 16000` or empty). Implement `list_input_devices` filtering `max_input_channels > 0` and deduplicating names by first matching HostAPI device. Implement `AudioRecorder`:
- Resolves `device_name` against `list_input_devices`; if not found, falls back to `device=None` (system default) and gets fallback sample rate from matched/default device (`48000` if unknown).
- Attempts `samplerate=16000` first; if stream creation fails and fallback rate != 16000, retries with fallback rate; wraps final failure in `AudioError`.
- In callback, copies `indata[:, 0]` (`float32`) into an in-memory chunk list capped at `MAX_RECORDING_SECONDS` worth of samples (strict memory bound, zero disk writes), and updates `current_level` with RMS `float(np.sqrt(np.mean(chunk * chunk)))` (also passed to `on_level` if provided, catching callback errors safely). Reset `current_level = 0.0` on `stop()` and `cancel()`.
- `stop()` stops & closes stream, concatenates chunks, resamples to 16kHz if needed, computes `duration_s = len(samples) / TARGET_SAMPLE_RATE`, clears chunks, and returns `RecordingResult`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_audio.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/audio.py tests/test_audio.py
git commit -m "feat: add in-memory AudioRecorder with resampling and device fallback"
```

---

### Task 4: Model Manager (Integrity Check & Atomic Mirror Download)

**Files:**
- Create: `src/voiceclip/model_manager.py`
- Test: `tests/test_model_manager.py`

**Interfaces:**
- Consumes: stdlib `urllib.request`, `tarfile`, `shutil`, `threading`
- Produces:
  - `ModelPaths(model_dir: Path, model_file: Path, tokens_file: Path)`
  - `ModelSource(name: str, kind: Literal["files", "tar_bz2"], urls: dict[str, str])`
  - `DEFAULT_SOURCES: tuple[ModelSource, ...]`
    1. `hf-mirror`: direct files `https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/resolve/main/{model.int8.onnx,tokens.txt}`
    2. `huggingface`: direct files `https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/resolve/main/{model.int8.onnx,tokens.txt}`
    3. `github-release`: `tar_bz2` `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2`
  - `ModelDownloadError(RuntimeError)`
  - `ModelManager(model_dir: Path, sources: Sequence[ModelSource] = DEFAULT_SOURCES, min_model_bytes: int = 10_000_000, opener: Callable | None = None)` with `get_paths() -> ModelPaths`, `is_ready() -> bool`, `ensure_model(on_progress: Callable[[int, str], None] | None = None) -> ModelPaths`

- [ ] **Step 1: Write failing tests in `tests/test_model_manager.py`**

```python
import io
import tarfile
from pathlib import Path
import pytest
from voiceclip.model_manager import (
    ModelDownloadError,
    ModelManager,
    ModelSource,
)


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_is_ready_requires_both_valid_files(tmp_path: Path) -> None:
    mgr = ModelManager(tmp_path / "model", min_model_bytes=16)
    assert mgr.is_ready() is False
    paths = mgr.get_paths()
    paths.model_dir.mkdir(parents=True)
    paths.model_file.write_bytes(b"short")
    paths.tokens_file.write_text("0 <blk>\n", encoding="utf-8")
    assert mgr.is_ready() is False
    paths.model_file.write_bytes(b"x" * 32)
    assert mgr.is_ready() is True


def test_ensure_model_falls_back_from_failed_primary_to_secondary_files(tmp_path: Path) -> None:
    sources = (
        ModelSource("primary", "files", {"model": "https://bad/model.onnx", "tokens": "https://bad/tokens.txt"}),
        ModelSource("backup", "files", {"model": "https://good/model.onnx", "tokens": "https://good/tokens.txt"}),
    )
    payloads = {
        "https://good/model.onnx": b"M" * 64,
        "https://good/tokens.txt": b"0 <blk>\n1 a\n",
    }

    def fake_opener(req, timeout=30):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url not in payloads:
            raise OSError("mirror down")
        return FakeResponse(payloads[url])

    progress: list[tuple[int, str]] = []
    mgr = ModelManager(tmp_path / "model", sources=sources, min_model_bytes=32, opener=fake_opener)
    paths = mgr.ensure_model(on_progress=lambda pct, stage: progress.append((pct, stage)))
    assert mgr.is_ready() is True
    assert paths.model_file.read_bytes() == b"M" * 64
    assert paths.tokens_file.read_bytes() == b"0 <blk>\n1 a\n"
    assert progress and progress[-1][0] == 100
    assert not list((tmp_path / "model").glob("*.tmp"))


def test_ensure_model_extracts_tar_bz2_fallback_atomically(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        for rel, data in [
            ("sense-voice/model.int8.onnx", b"O" * 64),
            ("sense-voice/tokens.txt", b"0 <blk>\n"),
        ]:
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    archive_bytes = buf.getvalue()

    sources = (ModelSource("gh", "tar_bz2", {"archive": "https://gh/model.tar.bz2"}),)
    mgr = ModelManager(
        tmp_path / "model",
        sources=sources,
        min_model_bytes=32,
        opener=lambda req, timeout=30: FakeResponse(archive_bytes),
    )
    paths = mgr.ensure_model()
    assert paths.model_file.read_bytes() == b"O" * 64
    assert paths.tokens_file.read_bytes() == b"0 <blk>\n"


def test_ensure_model_cleans_staging_and_raises_when_all_sources_fail(tmp_path: Path) -> None:
    sources = (ModelSource("bad", "files", {"model": "https://bad/m", "tokens": "https://bad/t"}),)
    mgr = ModelManager(
        tmp_path / "model",
        sources=sources,
        min_model_bytes=32,
        opener=lambda req, timeout=30: (_ for _ in ()).throw(OSError("offline")),
    )
    with pytest.raises(ModelDownloadError):
        mgr.ensure_model()
    assert mgr.is_ready() is False
    assert not list(tmp_path.glob("*.staging*"))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_model_manager.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'voiceclip.model_manager'`

- [ ] **Step 3: Implement `src/voiceclip/model_manager.py`**

Implement `ModelManager`:
- `is_ready()` checks both files exist, `model.int8.onnx` size >= `min_model_bytes`, and `tokens.txt` size > 0.
- `ensure_model()` acquires a per-instance `threading.Lock` (single-flight guard); re-checks `is_ready()` inside the lock.
- For each source in `sources`, downloads into a fresh sibling staging directory `model_dir.parent / f".{model_dir.name}.staging.{uuid}"` (`shutil.rmtree(..., ignore_errors=True)` in `finally`):
  - `"files"`: downloads `tokens` then `model` with `User-Agent: VoiceClip/0.1`, streaming 64KB chunks and reporting integer progress `0..99` via `on_progress(pct, source.name)`.
  - `"tar_bz2"`: streams archive to staging `.tar.bz2`, extracts only files whose basename is `model.int8.onnx` or `tokens.txt` (rejecting path traversal), verifies sizes.
  - Once both staged files pass size verification, atomically moves them via `os.replace` into `model_dir` and calls `on_progress(100, source.name)`.
- If all sources fail, raises `ModelDownloadError` listing the attempted sources and last error.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_model_manager.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/model_manager.py tests/test_model_manager.py
git commit -m "feat: add atomic ModelManager with CN mirror and GitHub fallback"
```

---

### Task 5: SenseVoice Recognizer with Output Sanitization & Idle Auto-Unload

**Files:**
- Create: `src/voiceclip/recognizer.py`
- Test: `tests/test_recognizer.py`

**Interfaces:**
- Consumes: `ModelPaths` from `voiceclip.model_manager`, `sherpa_onnx`, `numpy`
- Produces:
  - `clean_transcript(raw_text: str) -> str`
  - `SenseVoiceRecognizer(model_paths_provider: Callable[[], ModelPaths], idle_timeout_s: float = 300.0, num_threads: int = 4, engine_factory: Callable[[Path, Path, int], Any] | None = None, timer_factory: Callable[[float, Callable[[], None]], Any] | None = None)` with property `is_loaded: bool`, `ensure_loaded() -> None`, `transcribe(samples: np.ndarray, sample_rate: int = 16000) -> str`, `unload() -> bool`, `set_idle_timeout(seconds: float) -> None`, `close() -> None`

- [ ] **Step 1: Write failing tests in `tests/test_recognizer.py`**

```python
import threading
from pathlib import Path
import numpy as np
from voiceclip.model_manager import ModelPaths
from voiceclip.recognizer import SenseVoiceRecognizer, clean_transcript


class FakeStream:
    def __init__(self, text: str) -> None:
        self.result = type("Res", (), {"text": text})()
        self.waveforms: list[tuple[int, int]] = []

    def accept_waveform(self, sr: int, samples) -> None:
        self.waveforms.append((sr, len(samples)))


class FakeEngine:
    def __init__(self, text: str, gate: threading.Event | None = None, started: threading.Event | None = None) -> None:
        self.text = text
        self.gate = gate
        self.started = started

    def create_stream(self) -> FakeStream:
        return FakeStream(self.text)

    def decode_streams(self, streams) -> None:
        if self.started:
            self.started.set()
        if self.gate:
            self.gate.wait(timeout=5.0)


class FakeTimer:
    def __init__(self, delay: float, fn) -> None:
        self.delay = delay
        self.fn = fn
        self.cancelled = False
        self.started = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


def _paths(tmp_path: Path) -> ModelPaths:
    return ModelPaths(tmp_path, tmp_path / "model.int8.onnx", tmp_path / "tokens.txt")


def test_clean_transcript_strips_sensevoice_tags_and_whitespace() -> None:
    raw = "  <|zh|><|NEUTRAL|><|Speech|><|withitn|> 下午三点开个 sync meeting。 <|END|> "
    assert clean_transcript(raw) == "下午三点开个 sync meeting。"
    assert clean_transcript("<|nospeech|><|BGM|>   ") == ""


def test_recognizer_lazy_loads_transcribes_and_auto_unloads_on_idle(tmp_path: Path) -> None:
    timers: list[FakeTimer] = []
    created = {"count": 0}

    def factory(model_file: Path, tokens_file: Path, threads: int):
        created["count"] += 1
        return FakeEngine("<|zh|>你好 world！")

    def make_timer(delay: float, fn):
        t = FakeTimer(delay, fn)
        timers.append(t)
        return t

    rec = SenseVoiceRecognizer(
        model_paths_provider=lambda: _paths(tmp_path),
        idle_timeout_s=300.0,
        engine_factory=factory,
        timer_factory=make_timer,
    )
    assert rec.is_loaded is False
    text = rec.transcribe(np.zeros(16000, dtype=np.float32), 16000)
    assert text == "你好 world！"
    assert rec.is_loaded is True
    assert created["count"] == 1
    assert timers and timers[-1].delay == 300.0

    # Simulate idle timer firing -> unloads cleanly
    timers[-1].fn()
    assert rec.is_loaded is False


def test_idle_unload_deferred_while_transcribing(tmp_path: Path) -> None:
    started = threading.Event()
    gate = threading.Event()
    rec = SenseVoiceRecognizer(
        model_paths_provider=lambda: _paths(tmp_path),
        idle_timeout_s=0.0,
        engine_factory=lambda m, t, n: FakeEngine("ok", gate=gate, started=started),
    )
    result: list[str] = []
    worker = threading.Thread(
        target=lambda: result.append(rec.transcribe(np.zeros(8000, dtype=np.float32), 16000))
    )
    worker.start()
    assert started.wait(timeout=2.0)
    # Attempting unload mid-inference must defer (return False) and keep engine loaded
    assert rec.unload() is False
    assert rec.is_loaded is True
    gate.set()
    worker.join(timeout=2.0)
    assert result == ["ok"]
    assert rec.unload() is True
    assert rec.is_loaded is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_recognizer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'voiceclip.recognizer'`

- [ ] **Step 3: Implement `src/voiceclip/recognizer.py`**

Implement `clean_transcript` using regex `r"<\|[^|>]+\|>"` to remove SenseVoice tags, then `.strip()`.
Implement `SenseVoiceRecognizer`:
- Default `engine_factory` lazily imports `sherpa_onnx` and calls `sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(model_file), tokens=str(tokens_file), num_threads=num_threads, use_itn=True, language="", provider="cpu")`.
- Uses a `threading.Lock` protecting `_engine`, `_active_count`, `_idle_timer`, and `_idle_timeout_s`.
- `transcribe()` increments `_active_count` and cancels any pending idle timer before calling `decode_streams([stream])` (releasing the lock during `decode_streams` ONLY after grabbing a local reference to `engine`, while `_active_count > 0` blocks `unload()` from dropping `_engine`!). In `finally`, decrements `_active_count` and reschedules idle timer if `_idle_timeout_s > 0` and `_active_count == 0`.
- `unload()` checks `_active_count > 0` under lock -> returns `False`; otherwise cancels timer, clears `_engine = None`, calls `gc.collect()`, returns `True`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_recognizer.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/recognizer.py tests/test_recognizer.py
git commit -m "feat: add SenseVoiceRecognizer with tag cleanup and safe idle auto-unload"
```

---

### Task 6: Core Controller State Machine & Transcript History

**Files:**
- Create: `src/voiceclip/controller.py`
- Test: `tests/test_controller.py`

**Interfaces:**
- Consumes:
  - `AppConfig` (`voiceclip.config`)
  - `AudioRecorder`, `RecordingResult`, `AudioError` (`voiceclip.audio`)
  - `ModelManager`, `ModelDownloadError` (`voiceclip.model_manager`)
  - `SenseVoiceRecognizer` (`voiceclip.recognizer`)
  - `HotkeyManager` (`voiceclip.win32_hotkey`)
  - `ClipboardError` (`voiceclip.win32_clipboard`)
- Produces:
  - `AppState(str, Enum)`: `IDLE`, `DOWNLOADING`, `RECORDING`, `TRANSCRIBING`
  - `HudEvent(kind: Literal["hidden", "downloading", "loading", "recording", "transcribing", "copied", "error"], text: str = "", elapsed_s: float = 0.0, countdown_s: int | None = None, level: float = 0.0, progress_pct: int | None = None, auto_hide_ms: int | None = None)`
  - `HistoryEntry(text: str, timestamp: float)`
  - `MAX_HISTORY = 10`
  - `VoiceClipController(...)` with `state`, `history`, `start() -> bool`, `toggle_recording() -> None`, `cancel_recording() -> None`, `copy_history_item(index: int) -> bool`, `clear_history() -> None`, `apply_settings(new_config: AppConfig) -> tuple[bool, str]`, `shutdown() -> None`

- [ ] **Step 1: Write failing tests in `tests/test_controller.py`**

```python
import threading
import time
import numpy as np
from voiceclip.audio import RecordingResult
from voiceclip.config import AppConfig
from voiceclip.controller import AppState, HudEvent, MAX_HISTORY, VoiceClipController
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
    def __init__(self, text: str = "hello 你好。", gate: threading.Event | None = None, loaded: bool = True) -> None:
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
        return RecordingResult(np.zeros(n, dtype=np.float32), 16000, self.duration_s)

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

    # Empty transcript after >=0.3s speech also preserves clipboard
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
    # Rapid extra toggle while transcribing must NOT start a second recording
    ctrl.toggle_recording()
    assert recorder.start_calls == 1
    gate.set()
    assert _wait_until(lambda: ctrl.state == AppState.IDLE)
    ctrl.shutdown()

    # Also ignored during downloading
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_controller.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'voiceclip.controller'`

- [ ] **Step 3: Implement `src/voiceclip/controller.py`**

Implement `VoiceClipController`:
- Thread-safe state transitions protected by `threading.Lock`.
- `start()` starts `hotkey_manager` (if conflict, emits `"error"` HUD `快捷键 {hotkey} 已被其他软件占用，请在托盘设置中更换`, `auto_hide_ms=3500`); if `not model_manager.is_ready()`, kicks off background download immediately (`AppState.DOWNLOADING`).
- `toggle_recording()`:
  - `DOWNLOADING` / `TRANSCRIBING`: ignore (no-op).
  - `IDLE`: if `not model_manager.is_ready()`, starts background download; else calls `recorder.start()`, switches to `RECORDING`, enables `Esc` cancel via `hotkey_manager.set_cancel_enabled(True)`, starts background daemon thread calling `recognizer.ensure_loaded()`, and launches a lightweight 50ms tick loop that emits recording HUD events (`countdown_s = ceil(max_recording_s - elapsed)` when `elapsed >= warning_start_s`) and auto-triggers stop when `elapsed >= max_recording_s`.
  - `RECORDING`: disables `Esc` cancel, transitions to `TRANSCRIBING`, calls `recorder.stop()`, checks `duration_s < min_recording_s` (emits `"error"` `未检测到有效语音`, `auto_hide_ms=3500`, returns to `IDLE`), else spawns transcription worker that emits `"loading"` (`正在唤醒语音引擎...`) if `not recognizer.is_loaded` before calling `ensure_loaded()`, then emits `"transcribing"` (`正在转写...`) and runs `recognizer.transcribe()`; empty transcript emits `"error"` without changing clipboard; non-empty transcript prepends to `history` (capped at 10) BEFORE calling `clipboard_setter` so even if `ClipboardError` occurs the text is saved in recent history and user sees `"error"` `剪贴板被占用，可在托盘“最近识别”中复制`; on success emits `"copied"` with `text=transcript`, `auto_hide_ms=2500`.
- `apply_settings(new_config)`: validates & updates hotkey first (if changed); if `update_hotkey` returns `False`, returns `(False, f"快捷键 {new_config.hotkey} 已被占用或无效")` without mutating config; otherwise updates `recorder.set_device_name`, `recognizer.set_idle_timeout(new_config.idle_unload_minutes * 60)`, optional `autostart_setter(new_config.autostart)`, persists via `config_saver`, and returns `(True, "")`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_controller.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/controller.py tests/test_controller.py
git commit -m "feat: implement VoiceClipController state machine and history"
```

---

### Task 7: Non-Focus-Stealing Floating HUD Pill, Settings Dialog, and System Tray

**Files:**
- Create: `src/voiceclip/ui_hud.py`
- Create: `src/voiceclip/ui_settings.py`
- Create: `src/voiceclip/tray.py`
- Test: `tests/test_ui_and_tray.py`

**Interfaces:**
- Consumes:
  - `AppConfig` (`voiceclip.config`)
  - `AudioDevice` (`voiceclip.audio`)
  - `AppState`, `HudEvent`, `HistoryEntry` (`voiceclip.controller`)
  - `parse_hotkey` (`voiceclip.win32_hotkey`)
- Produces:
  - `voiceclip.ui_hud`:
    - `apply_noactivate_styles(hwnd: int) -> None`
    - `truncate_preview(text: str, max_chars: int = 36) -> str`
    - `format_elapsed(seconds: float) -> str`
    - `UiHost(on_stop_click: Callable[[], None], on_cancel_click: Callable[[], None])` with `post_hud(event: HudEvent) -> None`, `post_open_settings(current_config: AppConfig, devices: list[AudioDevice], on_save: Callable[[AppConfig], tuple[bool, str]]) -> None`, `post_quit() -> None`, `run_forever() -> None`
  - `voiceclip.ui_settings`:
    - `open_settings_dialog(parent: tk.Misc, current_config: AppConfig, devices: list[AudioDevice], on_save: Callable[[AppConfig], tuple[bool, str]]) -> tk.Toplevel`
  - `voiceclip.tray`:
    - `build_tray_icon_image(recording: bool) -> Image.Image`
    - `VoiceClipTray(on_toggle, on_open_settings, on_copy_history, on_clear_history, on_open_data_dir, on_quit, get_state, get_hotkey, get_history)` with `build_menu_items() -> list[pystray.MenuItem]`, `start_detached() -> None`, `refresh() -> None`, `stop() -> None`

- [ ] **Step 1: Write failing tests in `tests/test_ui_and_tray.py`**

```python
from PIL import Image
from voiceclip.controller import AppState, HistoryEntry, HudEvent
from voiceclip.tray import VoiceClipTray, build_tray_icon_image
from voiceclip.ui_hud import format_elapsed, truncate_preview


def test_hud_formatting_helpers() -> None:
    assert format_elapsed(0.0) == "00:00"
    assert format_elapsed(4.9) == "00:04"
    assert format_elapsed(30.0) == "00:30"
    assert truncate_preview("短句", max_chars=10) == "短句"
    assert truncate_preview("这是一句非常长非常长需要被截断的预览文本", max_chars=8) == "这是一句非常长非…"


def test_tray_icon_differs_between_idle_and_recording() -> None:
    idle_img = build_tray_icon_image(recording=False)
    rec_img = build_tray_icon_image(recording=True)
    assert isinstance(idle_img, Image.Image) and idle_img.size == (64, 64)
    assert isinstance(rec_img, Image.Image) and rec_img.size == (64, 64)
    assert idle_img.tobytes() != rec_img.tobytes()


def test_tray_menu_builds_dynamic_history_and_toggle_label() -> None:
    copied_indices: list[int] = []
    tray = VoiceClipTray(
        on_toggle=lambda: None,
        on_open_settings=lambda: None,
        on_copy_history=copied_indices.append,
        on_clear_history=lambda: None,
        on_open_data_dir=lambda: None,
        on_quit=lambda: None,
        get_state=lambda: AppState.IDLE,
        get_hotkey=lambda: "Alt+Space",
        get_history=lambda: [HistoryEntry("测试文本 A", 1.0), HistoryEntry("Test B", 2.0)],
    )
    items = list(tray.build_menu_items())
    labels = [item.text for item in items if hasattr(item, "text")]
    assert any("Alt+Space" in lbl and "开始录音" in lbl for lbl in labels)
    assert any("最近识别" in lbl for lbl in labels)
    assert any("设置" in lbl for lbl in labels)
    assert any("退出" in lbl for lbl in labels)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_ui_and_tray.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `ui_hud.py`, `ui_settings.py`, and `tray.py`**

- `ui_hud.py`:
  - Call `SetProcessDpiAwarenessContext` / `SetProcessDPIAware` cleanly (ignoring errors on older builds) so HUD & Settings are crisp on HiDPI screens.
  - Hidden `tk.Tk` root (`withdraw()`), pill `tk.Toplevel(root)` with `overrideredirect(True)`, dark sleek pill palette (`#1F242D` bg, `#F3F5F8` fg, `#FF5A5F` recording dot, `#22C55E` copied accent, `#F59E0B` warning/error), `attributes("-topmost", True)`, `attributes("-alpha", 0.94)`.
  - `apply_noactivate_styles(hwnd)`: resolves root HWND via `user32.GetAncestor(hwnd, 2)` (`GA_ROOT`) and adds `WS_EX_NOACTIVATE (0x08000000) | WS_EX_TOOLWINDOW (0x00000080) | WS_EX_TOPMOST (0x00000008)` via `GetWindowLongPtrW`/`SetWindowLongPtrW` (64-bit safe). Show pill using `ShowWindow(root_hwnd, SW_SHOWNOACTIVATE)` and `SetWindowPos(root_hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)` centered at bottom of primary monitor (`screen_h - h - 72`) so focus is NEVER stolen from the active app!
  - Clickable "结束" and "取消" labels on the pill during `recording` state invoking `on_stop_click` / `on_cancel_click`.
  - Polls `queue.Queue` every 30ms via `root.after(30, ...)` and cancels/schedules `auto_hide_ms` timers safely.
- `ui_settings.py`:
  - Singleton Toplevel window (re-focuses if already open) with:
    - Hotkey combobox (`Alt+Space`, `Ctrl+Shift+Space`, `Alt+V`, `F2`, `F8`, or custom typed combo validated via `parse_hotkey`).
    - Microphone combobox (`系统默认` + detected `AudioDevice` names).
    - Idle unload combobox (`2 分钟`, `5 分钟`, `10 分钟`, `永不卸载` mapping to `2, 5, 10, 0`).
    - Autostart checkbox (`开机自动启动`).
    - Inline error label displaying `on_save` conflict message if `ok is False`; closes window on `(True, "")`.
- `tray.py`:
  - `build_tray_icon_image(recording)`: draws a crisp 64×64 rounded dark badge with white mic silhouette when idle, or vibrant red `#EF4444` recording badge when recording.
  - `VoiceClipTray`: builds dynamic `pystray.Menu` with:
    - Default left-click item (`default=True`): `停止录音 ({hotkey})` when `RECORDING`, else `开始录音 ({hotkey})`.
    - `最近识别` submenu: lists up to 10 truncated history items (clicking calls `on_copy_history(idx)`), separator, `清空历史`; or disabled `(暂无记录)` when empty.
    - `设置...`, `打开数据目录`, separator, `退出`.
  - `refresh()` updates `icon.icon` and calls `icon.update_menu()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_ui_and_tray.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/ui_hud.py src/voiceclip/ui_settings.py src/voiceclip/tray.py tests/test_ui_and_tray.py
git commit -m "feat: add non-focus-stealing HUD pill, Settings dialog, and system tray"
```

---

### Task 8: Application Wiring, Silent Launchers, README, and Real-Model E2E Verification

**Files:**
- Create: `src/voiceclip/__main__.py`
- Create: `launch.vbs`
- Create: `launch.cmd`
- Create: `README.md`
- Test: `tests/test_e2e_sensevoice.py`

**Interfaces:**
- Consumes: all `voiceclip.*` modules from Tasks 1–7
- Produces:
  - `voiceclip.__main__.main() -> int`
  - Silent double-clickable launcher `launch.vbs` (invokes `.venv\Scripts\pythonw.exe -m voiceclip` with hidden window) and debug launcher `launch.cmd`
  - Real-model E2E test proving SenseVoice-Small int8 download, `sherpa-onnx` decoding, and idle unload on this machine

- [ ] **Step 1: Write `src/voiceclip/__main__.py`, `launch.vbs`, `launch.cmd`, and `README.md`**

- `src/voiceclip/__main__.py`:
  - Acquires `SingleInstanceMutex()`; if already running, calls `show_info_box("VoiceClip", "VoiceClip 已在后台系统托盘运行。")` and returns `0`.
  - Calls `setup_logging()`, `load_config()`, creates `ModelManager(get_models_dir())`, `SenseVoiceRecognizer(model_manager.get_paths, idle_timeout_s=cfg.idle_unload_minutes * 60)`, `AudioRecorder(device_name=cfg.mic_device)`, `UiHost`, `HotkeyManager`, `VoiceClipController`, and `VoiceClipTray`.
  - Connects `autostart_setter` using `build_autostart_command(Path(sys.executable).with_name("pythonw.exe"), project_root)` -> `set_autostart`.
  - Connects `on_open_data_dir` via `os.startfile(str(get_data_dir()))` (ensuring directory exists first).
  - Connects `on_quit` -> `controller.shutdown()`, `tray.stop()`, `ui.post_quit()`.
  - Starts `tray.start_detached()`, `controller.start()`, runs `ui.run_forever()` on main thread, and guarantees cleanup in `finally`.
- `launch.vbs`: resolves its own directory via `Scripting.FileSystemObject`, sets `shell.CurrentDirectory` to project root, and runs `.venv\Scripts\pythonw.exe -m voiceclip` with `WScript.Shell.Run cmd, 0, False` (zero console window).
- `launch.cmd`: runs `.venv\Scripts\python.exe -m voiceclip` from `%~dp0`.
- `README.md`: concise Chinese guide covering double-click launch (`launch.vbs`), default hotkey (`Alt+Space`), `Esc` cancel, tray history/settings, data/model directory (`%LOCALAPPDATA%\VoiceClip`), and running tests.

- [ ] **Step 2: Write the real-model E2E verification test in `tests/test_e2e_sensevoice.py`**

```python
import numpy as np
from voiceclip.config import get_models_dir
from voiceclip.model_manager import ModelManager
from voiceclip.recognizer import SenseVoiceRecognizer


def test_real_sensevoice_model_downloads_decodes_and_unloads() -> None:
    mgr = ModelManager(get_models_dir())
    paths = mgr.ensure_model()
    assert paths.model_file.exists() and paths.model_file.stat().st_size > 10_000_000
    assert paths.tokens_file.exists() and paths.tokens_file.stat().st_size > 0

    rec = SenseVoiceRecognizer(model_paths_provider=mgr.get_paths, idle_timeout_s=0.0)
    try:
        # Decode 1.0s silent/low-amplitude waveform to verify real ONNX runtime + ITN pipeline
        silence = np.zeros(16000, dtype=np.float32)
        text = rec.transcribe(silence, 16000)
        assert isinstance(text, str)
        assert rec.is_loaded is True
        assert rec.unload() is True
        assert rec.is_loaded is False
    finally:
        rec.close()
```

- [ ] **Step 3: Run full unit + integration + real-model E2E test suite**

Run: `uv run pytest -v`
Expected: All unit/integration tests and `test_real_sensevoice_model_downloads_decodes_and_unloads` PASS (and real SenseVoice-Small int8 model is now cached in `%LOCALAPPDATA%\VoiceClip\models\sense-voice-int8` ready for immediate first launch!).

- [ ] **Step 4: Smoke-test `pythonw.exe -m voiceclip` startup & single-instance mutex**

Verify the module imports cleanly under `.venv\Scripts\python.exe -c "import voiceclip.__main__"` and verify `launch.vbs` points to `.venv\Scripts\pythonw.exe`.

- [ ] **Step 5: Commit**

```powershell
git add src/voiceclip/__main__.py launch.vbs launch.cmd README.md tests/test_e2e_sensevoice.py
git commit -m "feat: wire application entrypoint, silent Windows launcher, and E2E test"
```
