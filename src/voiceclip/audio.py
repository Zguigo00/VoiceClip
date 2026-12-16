"""In-memory 16kHz mono float32 audio recorder with native-rate resampling fallback."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
import threading
import time
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000
MAX_RECORDING_SECONDS = 30.0
MIN_RECORDING_SECONDS = 0.3
FALLBACK_SAMPLE_RATE = 48000


class AudioError(RuntimeError):
    """Raised when no audio input stream can be opened or recorded."""


@dataclass(frozen=True, slots=True)
class AudioDevice:
    """An available microphone input device."""

    index: int
    name: str
    default_samplerate: float


@dataclass(frozen=True, slots=True)
class RecordingResult:
    """In-memory captured audio normalized to 16kHz mono float32."""

    samples: np.ndarray
    sample_rate: int
    duration_s: float


def _default_device_query() -> list[dict[str, Any]]:
    import sounddevice as sd

    devices = sd.query_devices()
    return [dict(dev) for dev in devices]


def _default_stream_factory(
    *,
    samplerate: int,
    channels: int,
    dtype: str,
    device: int | None,
    callback: Callable[..., None],
) -> Any:
    import sounddevice as sd

    return sd.InputStream(
        samplerate=samplerate,
        channels=channels,
        dtype=dtype,
        device=device,
        callback=callback,
    )


def list_input_devices(
    device_query: Callable[[], list[dict[str, Any]]] | None = None,
) -> list[AudioDevice]:
    """Return deduplicated available input devices (max_input_channels > 0)."""
    query = device_query or _default_device_query
    try:
        raw_devices = query()
    except Exception:
        logger.exception("Failed to enumerate audio input devices")
        return []

    seen_names: set[str] = set()
    result: list[AudioDevice] = []
    for idx, info in enumerate(raw_devices):
        try:
            max_in = int(info.get("max_input_channels", 0))
        except (TypeError, ValueError):
            max_in = 0
        if max_in <= 0:
            continue
        name = str(info.get("name", "")).strip()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        try:
            default_sr = float(info.get("default_samplerate", TARGET_SAMPLE_RATE))
        except (TypeError, ValueError):
            default_sr = float(TARGET_SAMPLE_RATE)
        result.append(AudioDevice(index=idx, name=name, default_samplerate=default_sr))
    return result


def resample_to_16k(samples: np.ndarray, orig_sr: int) -> np.ndarray:
    """Resample 1D float32 audio from orig_sr to 16000Hz via linear interpolation."""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size == 0 or orig_sr <= 0 or orig_sr == TARGET_SAMPLE_RATE:
        return arr
    target_len = max(1, int(round(arr.size * TARGET_SAMPLE_RATE / orig_sr)))
    if arr.size == 1:
        return np.full(target_len, arr[0], dtype=np.float32)
    src_positions = np.linspace(0.0, float(arr.size - 1), num=target_len, dtype=np.float64)
    indices = np.arange(arr.size, dtype=np.float64)
    resampled = np.interp(src_positions, indices, arr.astype(np.float64))
    return resampled.astype(np.float32)


class AudioRecorder:
    """Captures mono float32 microphone audio strictly in memory."""

    def __init__(
        self,
        device_name: str | None = None,
        on_level: Callable[[float], None] | None = None,
        stream_factory: Callable[..., Any] | None = None,
        device_query: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        self._device_name = device_name
        self._on_level = on_level
        self._stream_factory = stream_factory or _default_stream_factory
        self._device_query = device_query or _default_device_query
        self._lock = threading.Lock()
        self._stream: Any | None = None
        self._chunks: list[np.ndarray] = []
        self._buffered_samples = 0
        self._capture_rate = TARGET_SAMPLE_RATE
        self._max_samples = int(TARGET_SAMPLE_RATE * MAX_RECORDING_SECONDS)
        self._started_at = 0.0
        self._is_recording = False
        self._current_level = 0.0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._is_recording

    @property
    def current_level(self) -> float:
        with self._lock:
            return self._current_level

    def set_device_name(self, device_name: str | None) -> None:
        with self._lock:
            self._device_name = device_name

    def elapsed_seconds(self) -> float:
        with self._lock:
            if not self._is_recording or self._started_at <= 0.0:
                return 0.0
            return max(0.0, time.monotonic() - self._started_at)

    def start(self) -> None:
        """Open and start the microphone input stream, falling back gracefully on device/rate."""
        with self._lock:
            if self._is_recording:
                return
            device_name = self._device_name

        device_index, fallback_rate = self._resolve_device(device_name)
        candidate_rates: list[int] = []
        for rate in (TARGET_SAMPLE_RATE, fallback_rate, FALLBACK_SAMPLE_RATE, 44100):
            if rate > 0 and rate not in candidate_rates:
                candidate_rates.append(rate)

        stream: Any | None = None
        chosen_rate = TARGET_SAMPLE_RATE
        last_error: Exception | None = None

        for rate in candidate_rates:
            with self._lock:
                self._chunks = []
                self._buffered_samples = 0
                self._capture_rate = rate
                self._max_samples = int(rate * MAX_RECORDING_SECONDS)
                self._current_level = 0.0
                self._started_at = time.monotonic()
                self._is_recording = True
            try:
                stream = self._stream_factory(
                    samplerate=rate,
                    channels=1,
                    dtype="float32",
                    device=device_index,
                    callback=self._audio_callback,
                )
                stream.start()
                chosen_rate = rate
                break
            except Exception as exc:
                last_error = exc
                with self._lock:
                    self._is_recording = False
                    self._started_at = 0.0
                    self._chunks = []
                    self._buffered_samples = 0
                if stream is not None:
                    self._close_stream_quietly(stream)
                    stream = None

        if stream is None:
            raise AudioError(f"无法打开麦克风录音：{last_error}") from last_error

        with self._lock:
            self._stream = stream
            self._capture_rate = chosen_rate

    def stop(self) -> RecordingResult:
        """Stop capture, close stream, clear buffers, and return 16kHz float32 audio."""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._is_recording = False
            self._started_at = 0.0
            self._current_level = 0.0
            capture_rate = self._capture_rate

        if stream is not None:
            self._close_stream_quietly(stream)

        with self._lock:
            chunks = self._chunks
            self._chunks = []
            self._buffered_samples = 0

        if not chunks:
            empty = np.zeros(0, dtype=np.float32)
            return RecordingResult(samples=empty, sample_rate=TARGET_SAMPLE_RATE, duration_s=0.0)

        merged = np.concatenate(chunks).astype(np.float32, copy=False)
        normalized = resample_to_16k(merged, capture_rate)
        duration_s = float(normalized.size) / float(TARGET_SAMPLE_RATE)
        return RecordingResult(
            samples=normalized,
            sample_rate=TARGET_SAMPLE_RATE,
            duration_s=duration_s,
        )

    def cancel(self) -> None:
        """Stop capture immediately and discard all buffered audio."""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._is_recording = False
            self._started_at = 0.0
            self._current_level = 0.0
            self._chunks = []
            self._buffered_samples = 0

        if stream is not None:
            self._close_stream_quietly(stream)

    def _resolve_device(self, device_name: str | None) -> tuple[int | None, int]:
        devices = list_input_devices(self._device_query)
        if device_name:
            for dev in devices:
                if dev.name == device_name:
                    return dev.index, int(round(dev.default_samplerate))
            logger.warning("Saved microphone '%s' not found; falling back to default", device_name)

        default_rate = self._query_default_input_samplerate()
        if default_rate <= 0:
            default_rate = FALLBACK_SAMPLE_RATE
            if devices:
                default_rate = int(round(devices[0].default_samplerate)) or FALLBACK_SAMPLE_RATE
        return None, default_rate

    def _query_default_input_samplerate(self) -> int:
        if self._device_query is not _default_device_query:
            return 0
        try:
            import sounddevice as sd

            info = sd.query_devices(kind="input")
            return int(round(float(info.get("default_samplerate", 0))))
        except Exception:
            return 0

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        _ = (frames, time_info, status)
        if indata is None or indata.size == 0:
            return
        chunk = np.asarray(indata, dtype=np.float32)
        if chunk.ndim > 1:
            chunk = chunk[:, 0]
        chunk = chunk.copy()
        rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0

        with self._lock:
            if not self._is_recording:
                return
            self._current_level = rms
            remaining = self._max_samples - self._buffered_samples
            if remaining > 0:
                if chunk.size > remaining:
                    chunk = chunk[:remaining]
                self._chunks.append(chunk)
                self._buffered_samples += chunk.size

        if self._on_level is not None:
            try:
                self._on_level(rms)
            except Exception:
                pass

    @staticmethod
    def _close_stream_quietly(stream: Any) -> None:
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass
