"""SenseVoice-Small (int8) sherpa-onnx recognizer with tag cleanup and safe idle auto-unload."""

from __future__ import annotations

from collections.abc import Callable
import gc
import logging
from pathlib import Path
import re
import threading
from typing import Any

import numpy as np

from voiceclip.model_manager import ModelPaths

logger = logging.getLogger(__name__)

_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]+\|>")


def clean_transcript(raw_text: str) -> str:
    """Strip SenseVoice metadata tags (<|zh|>, <|NEUTRAL|>, etc.) and surrounding whitespace."""
    if not raw_text:
        return ""
    cleaned = _SENSEVOICE_TAG_RE.sub("", raw_text)
    return cleaned.strip()


def _default_engine_factory(model_file: Path, tokens_file: Path, num_threads: int) -> Any:
    import sherpa_onnx

    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_file),
        tokens=str(tokens_file),
        num_threads=num_threads,
        use_itn=True,
        language="",
        provider="cpu",
    )


def _default_timer_factory(delay: float, callback: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay, callback)
    timer.daemon = True
    return timer


class SenseVoiceRecognizer:
    """Thread-safe lazy-loading wrapper around sherpa-onnx SenseVoice-Small."""

    def __init__(
        self,
        model_paths_provider: Callable[[], ModelPaths],
        idle_timeout_s: float = 300.0,
        num_threads: int = 4,
        engine_factory: Callable[[Path, Path, int], Any] | None = None,
        timer_factory: Callable[[float, Callable[[], None]], Any] | None = None,
    ) -> None:
        self._model_paths_provider = model_paths_provider
        self._idle_timeout_s = max(0.0, float(idle_timeout_s))
        self._num_threads = max(1, int(num_threads))
        self._engine_factory = engine_factory or _default_engine_factory
        self._timer_factory = timer_factory or _default_timer_factory

        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._engine: Any | None = None
        self._active_count = 0
        self._idle_timer: Any | None = None

    @property
    def is_loaded(self) -> bool:
        with self._lock:
            return self._engine is not None

    def ensure_loaded(self) -> None:
        """Load the ONNX recognizer if not already resident, resetting the idle timer."""
        with self._lock:
            if self._engine is not None:
                self._reschedule_idle_locked()
                return
            self._cancel_idle_locked()

        self._load_engine()

        with self._lock:
            if self._active_count == 0 and self._engine is not None:
                self._reschedule_idle_locked()

    def transcribe(self, samples: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe 16kHz float32 mono audio into cleaned text with ITN/punctuation."""
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return ""

        with self._lock:
            self._active_count += 1
            self._cancel_idle_locked()
            engine = self._engine

        try:
            if engine is None:
                engine = self._load_engine()
            stream = engine.create_stream()
            stream.accept_waveform(sample_rate, arr)
            engine.decode_streams([stream])
            raw_text = getattr(getattr(stream, "result", None), "text", "") or ""
            return clean_transcript(raw_text)
        finally:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
                if self._active_count == 0 and self._engine is not None:
                    self._reschedule_idle_locked()

    def unload(self) -> bool:
        """Release the ONNX recognizer to reclaim RAM; returns False if decode is active."""
        with self._lock:
            if self._active_count > 0:
                logger.info("Deferring recognizer unload while transcription is active")
                return False
            self._cancel_idle_locked()
            if self._engine is None:
                return True
            self._engine = None

        gc.collect()
        logger.info("Unloaded SenseVoice recognizer after idle period")
        return True

    def set_idle_timeout(self, seconds: float) -> None:
        """Update the idle auto-unload delay (<= 0 disables auto-unload)."""
        with self._lock:
            self._idle_timeout_s = max(0.0, float(seconds))
            if self._engine is not None and self._active_count == 0:
                self._reschedule_idle_locked()
            elif self._idle_timeout_s <= 0.0:
                self._cancel_idle_locked()

    def close(self) -> None:
        """Cancel idle timer and unload recognizer if idle."""
        with self._lock:
            self._cancel_idle_locked()
        self.unload()

    def _load_engine(self) -> Any:
        with self._load_lock:
            with self._lock:
                if self._engine is not None:
                    return self._engine
            paths = self._model_paths_provider()
            logger.info("Loading SenseVoice model from %s", paths.model_file)
            engine = self._engine_factory(paths.model_file, paths.tokens_file, self._num_threads)
            with self._lock:
                self._engine = engine
            return engine

    def _cancel_idle_locked(self) -> None:
        if self._idle_timer is not None:
            try:
                self._idle_timer.cancel()
            except Exception:
                pass
            self._idle_timer = None

    def _reschedule_idle_locked(self) -> None:
        self._cancel_idle_locked()
        if self._idle_timeout_s <= 0.0:
            return
        timer = self._timer_factory(self._idle_timeout_s, self._on_idle_timeout)
        self._idle_timer = timer
        timer.start()

    def _on_idle_timeout(self) -> None:
        self.unload()
