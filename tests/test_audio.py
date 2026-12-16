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


def test_recorder_tries_true_default_input_rate_and_standard_fallbacks() -> None:
    opened_rates: list[int] = []

    def fake_devices():
        return [
            {"name": "Sound Mapper", "max_input_channels": 2, "default_samplerate": 44100.0},
            {"name": "Actual Mic", "max_input_channels": 1, "default_samplerate": 48000.0},
        ]

    def fake_stream_factory(*, samplerate, channels, dtype, device, callback):
        opened_rates.append(int(samplerate))
        if int(samplerate) != 48000:
            raise RuntimeError(f"Rate {samplerate} unsupported")
        return FakeStream(int(samplerate), callback)

    rec = AudioRecorder(
        device_name=None,
        stream_factory=fake_stream_factory,
        device_query=fake_devices,
    )
    rec.start()
    assert 48000 in opened_rates
    rec.cancel()

