"""SenseVoice-Small int8 model verification and atomic mirror downloader."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import shutil
import tarfile
import threading
from typing import Any, Literal
import urllib.request
import uuid

logger = logging.getLogger(__name__)

MODEL_FILENAME = "model.int8.onnx"
TOKENS_FILENAME = "tokens.txt"
DEFAULT_MIN_MODEL_BYTES = 150_000_000
CHUNK_SIZE = 65_536
HTTP_TIMEOUT_S = 30.0
USER_AGENT = "VoiceClip/0.1"


class ModelDownloadError(RuntimeError):
    """Raised when downloading or validating the local ASR model fails."""


@dataclass(frozen=True, slots=True)
class ModelPaths:
    """Resolved file paths for the local SenseVoice-Small int8 model."""

    model_dir: Path
    model_file: Path
    tokens_file: Path


@dataclass(frozen=True, slots=True)
class ModelSource:
    """A single downloadable model source (direct files or tar.bz2 archive)."""

    name: str
    kind: Literal["files", "tar_bz2"]
    urls: dict[str, str]


DEFAULT_SOURCES: tuple[ModelSource, ...] = (
    ModelSource(
        name="hf-mirror",
        kind="files",
        urls={
            "model": (
                "https://hf-mirror.com/csukuangfj/"
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
                "resolve/main/model.int8.onnx"
            ),
            "tokens": (
                "https://hf-mirror.com/csukuangfj/"
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
                "resolve/main/tokens.txt"
            ),
        },
    ),
    ModelSource(
        name="huggingface",
        kind="files",
        urls={
            "model": (
                "https://huggingface.co/csukuangfj/"
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
                "resolve/main/model.int8.onnx"
            ),
            "tokens": (
                "https://huggingface.co/csukuangfj/"
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
                "resolve/main/tokens.txt"
            ),
        },
    ),
    ModelSource(
        name="github-release",
        kind="tar_bz2",
        urls={
            "archive": (
                "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
            ),
        },
    ),
)


class ModelManager:
    """Checks integrity and atomically downloads SenseVoice-Small int8 model assets."""

    def __init__(
        self,
        model_dir: Path,
        sources: Sequence[ModelSource] = DEFAULT_SOURCES,
        min_model_bytes: int = DEFAULT_MIN_MODEL_BYTES,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._model_dir = Path(model_dir)
        self._sources = tuple(sources)
        self._min_model_bytes = max(1, int(min_model_bytes))
        self._opener = opener or urllib.request.urlopen
        self._lock = threading.Lock()

    def get_paths(self) -> ModelPaths:
        return ModelPaths(
            model_dir=self._model_dir,
            model_file=self._model_dir / MODEL_FILENAME,
            tokens_file=self._model_dir / TOKENS_FILENAME,
        )

    def is_ready(self) -> bool:
        paths = self.get_paths()
        return self._files_valid(paths.model_file, paths.tokens_file)

    def ensure_model(
        self,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> ModelPaths:
        """Ensure valid local model files exist, downloading atomically with mirror fallback."""
        with self._lock:
            paths = self.get_paths()
            if self._files_valid(paths.model_file, paths.tokens_file):
                if on_progress is not None:
                    on_progress(100, "cached")
                return paths

            self._model_dir.parent.mkdir(parents=True, exist_ok=True)
            errors: list[str] = []

            for source in self._sources:
                staging_dir = self._model_dir.parent / (
                    f".{self._model_dir.name}.staging.{uuid.uuid4().hex}"
                )
                try:
                    staging_dir.mkdir(parents=True, exist_ok=True)
                    logger.info("Downloading SenseVoice model from source '%s'", source.name)
                    staged_model, staged_tokens = self._fetch_source(
                        source, staging_dir, on_progress
                    )
                    if not self._files_valid(staged_model, staged_tokens):
                        raise ModelDownloadError(
                            f"源 {source.name} 下载的模型文件不完整"
                        )
                    self._model_dir.mkdir(parents=True, exist_ok=True)
                    os.replace(staged_tokens, paths.tokens_file)
                    os.replace(staged_model, paths.model_file)
                    if on_progress is not None:
                        on_progress(100, source.name)
                    logger.info("SenseVoice model ready in %s", self._model_dir)
                    return paths
                except Exception as exc:
                    msg = f"{source.name}: {exc}"
                    logger.warning("Model download attempt failed (%s)", msg)
                    errors.append(msg)
                finally:
                    shutil.rmtree(staging_dir, ignore_errors=True)

            summary = "; ".join(errors) if errors else "未配置下载源"
            raise ModelDownloadError(f"语音模型下载失败（{summary}）")

    def _files_valid(self, model_file: Path, tokens_file: Path) -> bool:
        try:
            return (
                model_file.is_file()
                and tokens_file.is_file()
                and model_file.stat().st_size >= self._min_model_bytes
                and tokens_file.stat().st_size > 0
            )
        except OSError:
            return False

    def _fetch_source(
        self,
        source: ModelSource,
        staging_dir: Path,
        on_progress: Callable[[int, str], None] | None,
    ) -> tuple[Path, Path]:
        staged_model = staging_dir / MODEL_FILENAME
        staged_tokens = staging_dir / TOKENS_FILENAME

        if source.kind == "files":
            self._download_file(
                source.urls["tokens"],
                staged_tokens,
                on_progress=None,
                stage_name=source.name,
            )
            self._download_file(
                source.urls["model"],
                staged_model,
                on_progress=on_progress,
                stage_name=source.name,
                max_pct=99,
            )
            return staged_model, staged_tokens

        if source.kind == "tar_bz2":
            archive_path = staging_dir / "model.tar.bz2"
            self._download_file(
                source.urls["archive"],
                archive_path,
                on_progress=on_progress,
                stage_name=source.name,
                max_pct=92,
            )
            if on_progress is not None:
                on_progress(95, source.name)
            self._extract_tar_bz2(archive_path, staged_model, staged_tokens)
            return staged_model, staged_tokens

        raise ModelDownloadError(f"不支持的模型源类型: {source.kind}")

    def _download_file(
        self,
        url: str,
        dest: Path,
        on_progress: Callable[[int, str], None] | None,
        stage_name: str,
        max_pct: int = 99,
    ) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        last_reported = -1
        with self._opener(req, timeout=HTTP_TIMEOUT_S) as resp:
            content_length = 0
            headers = getattr(resp, "headers", None)
            if headers is not None:
                raw_len = headers.get("Content-Length")
                if raw_len:
                    try:
                        content_length = int(raw_len)
                    except ValueError:
                        content_length = 0

            downloaded = 0
            with dest.open("wb") as out:
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None and content_length > 0:
                        pct = min(max_pct, int((downloaded * max_pct) / content_length))
                        if pct != last_reported:
                            last_reported = pct
                            on_progress(pct, stage_name)

            if content_length > 0 and downloaded != content_length:
                raise ModelDownloadError(
                    f"下载不完整（预期 {content_length} 字节，实际 {downloaded} 字节）"
                )

    @staticmethod
    def _extract_tar_bz2(
        archive_path: Path,
        staged_model: Path,
        staged_tokens: Path,
    ) -> None:
        targets = {
            MODEL_FILENAME: staged_model,
            TOKENS_FILENAME: staged_tokens,
        }
        with tarfile.open(archive_path, mode="r:bz2") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                basename = Path(member.name).name
                dest = targets.get(basename)
                if dest is None:
                    continue
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, length=CHUNK_SIZE)
