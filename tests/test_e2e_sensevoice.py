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
        silence = np.zeros(16000, dtype=np.float32)
        text = rec.transcribe(silence, 16000)
        assert isinstance(text, str)
        assert rec.is_loaded is True
        assert rec.unload() is True
        assert rec.is_loaded is False
    finally:
        rec.close()
