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
