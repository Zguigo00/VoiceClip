import io
from pathlib import Path
import tarfile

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
        ModelSource(
            "primary",
            "files",
            {"model": "https://bad/model.onnx", "tokens": "https://bad/tokens.txt"},
        ),
        ModelSource(
            "backup",
            "files",
            {"model": "https://good/model.onnx", "tokens": "https://good/tokens.txt"},
        ),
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


def test_ensure_model_rejects_truncated_download_and_falls_back(tmp_path: Path) -> None:
    class TruncatedResponse(io.BytesIO):
        def __init__(self, data: bytes, advertised_length: int) -> None:
            super().__init__(data)
            self.headers = {"Content-Length": str(advertised_length)}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    sources = (
        ModelSource(
            "truncated-mirror",
            "files",
            {"model": "https://trunc/model.onnx", "tokens": "https://trunc/tokens.txt"},
        ),
        ModelSource(
            "good-mirror",
            "files",
            {"model": "https://good/model.onnx", "tokens": "https://good/tokens.txt"},
        ),
    )

    def fake_opener(req, timeout=30):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url == "https://trunc/model.onnx":
            # Advertises 200 bytes but stream drops after 64 bytes (>= min_model_bytes=32!)
            return TruncatedResponse(b"X" * 64, advertised_length=200)
        if url in ("https://trunc/tokens.txt", "https://good/tokens.txt"):
            return FakeResponse(b"0 <blk>\n")
        return FakeResponse(b"G" * 200)

    mgr = ModelManager(tmp_path / "model", sources=sources, min_model_bytes=32, opener=fake_opener)
    paths = mgr.ensure_model()
    assert paths.model_file.read_bytes() == b"G" * 200

