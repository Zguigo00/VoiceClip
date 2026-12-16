from pathlib import Path
import threading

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
    def __init__(
        self,
        text: str,
        gate: threading.Event | None = None,
        started: threading.Event | None = None,
    ) -> None:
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
    assert rec.unload() is False
    assert rec.is_loaded is True
    gate.set()
    worker.join(timeout=2.0)
    assert result == ["ok"]
    assert rec.unload() is True
    assert rec.is_loaded is False
