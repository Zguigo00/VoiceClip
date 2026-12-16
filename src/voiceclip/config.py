"""Configuration persistence, data directory resolution, and logging setup."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

ENV_DATA_DIR = "VOICECLIP_DATA_DIR"
DEFAULT_HOTKEY = "Alt+Space"
DEFAULT_IDLE_UNLOAD_MINUTES = 5
MODEL_SUBDIR_NAME = "sense-voice-int8"


@dataclass(slots=True)
class AppConfig:
    """User-configurable settings for VoiceClip."""

    hotkey: str = DEFAULT_HOTKEY
    mic_device: str | None = None
    idle_unload_minutes: int = DEFAULT_IDLE_UNLOAD_MINUTES
    autostart: bool = False


def get_data_dir() -> Path:
    """Return the root data directory, respecting VOICECLIP_DATA_DIR override."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "VoiceClip"
    return Path.home() / "AppData" / "Local" / "VoiceClip"


def get_models_dir(data_dir: Path | None = None) -> Path:
    """Return the directory storing the quantized SenseVoice-Small model files."""
    base = data_dir if data_dir is not None else get_data_dir()
    return base / "models" / MODEL_SUBDIR_NAME


def get_config_path(data_dir: Path | None = None) -> Path:
    """Return the path to config.json."""
    base = data_dir if data_dir is not None else get_data_dir()
    return base / "config.json"


def get_log_path(data_dir: Path | None = None) -> Path:
    """Return the path to the rotating log file."""
    base = data_dir if data_dir is not None else get_data_dir()
    return base / "voiceclip.log"


def load_config(path: Path | None = None) -> AppConfig:
    """Load AppConfig from JSON, recovering cleanly to defaults on missing or corrupt files."""
    cfg_path = path if path is not None else get_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return AppConfig()
    if not isinstance(raw, dict):
        return AppConfig()

    hotkey = raw.get("hotkey", DEFAULT_HOTKEY)
    if not isinstance(hotkey, str) or not hotkey.strip():
        hotkey = DEFAULT_HOTKEY
    else:
        hotkey = hotkey.strip()

    mic_device = raw.get("mic_device", None)
    if mic_device is not None:
        if not isinstance(mic_device, str) or not mic_device.strip():
            mic_device = None
        else:
            mic_device = mic_device.strip()

    idle_raw = raw.get("idle_unload_minutes", DEFAULT_IDLE_UNLOAD_MINUTES)
    if isinstance(idle_raw, bool) or not isinstance(idle_raw, (int, float)):
        idle_minutes = DEFAULT_IDLE_UNLOAD_MINUTES
    else:
        idle_minutes = max(0, int(idle_raw))

    autostart = bool(raw.get("autostart", False))

    return AppConfig(
        hotkey=hotkey,
        mic_device=mic_device,
        idle_unload_minutes=idle_minutes,
        autostart=autostart,
    )


def save_config(cfg: AppConfig, path: Path | None = None) -> None:
    """Atomically write AppConfig as UTF-8 JSON."""
    cfg_path = path if path is not None else get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
    payload = json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n"
    tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, cfg_path)


def setup_logging(log_path: Path | None = None) -> logging.Logger:
    """Configure rotating UTF-8 file logging for the voiceclip package."""
    target = log_path if log_path is not None else get_log_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("voiceclip")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except OSError:
            pass

    handler = RotatingFileHandler(
        target,
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    return logger
