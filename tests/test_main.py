import uuid

from voiceclip import __main__ as main_mod
from voiceclip.win32_system import SingleInstanceMutex


def test_main_shows_info_and_exits_zero_when_already_running(monkeypatch) -> None:
    mutex_name = f"Local\\VoiceClipMainTest_{uuid.uuid4().hex}"
    messages: list[tuple[str, str]] = []
    holder = SingleInstanceMutex(mutex_name)
    assert holder.acquire() is True
    try:
        monkeypatch.setattr(main_mod, "MUTEX_NAME", mutex_name)
        monkeypatch.setattr(main_mod, "show_info_box", lambda title, msg: messages.append((title, msg)))
        assert main_mod.main() == 0
        assert len(messages) == 1
        assert "托盘" in messages[0][1]
    finally:
        holder.release()


def test_main_logs_and_shows_error_box_on_unhandled_startup_exception(tmp_path, monkeypatch) -> None:
    mutex_name = f"Local\\VoiceClipMainErrTest_{uuid.uuid4().hex}"
    messages: list[tuple[str, str]] = []
    monkeypatch.setenv("VOICECLIP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main_mod, "MUTEX_NAME", mutex_name)
    monkeypatch.setattr(main_mod, "show_info_box", lambda title, msg: messages.append((title, msg)))
    monkeypatch.setattr(main_mod, "load_config", lambda: (_ for _ in ()).throw(RuntimeError("boom-startup")))

    rc = main_mod.main()
    assert rc == 1
    assert len(messages) == 1
    assert "boom-startup" in messages[0][1] or "启动失败" in messages[0][1]
    log_text = (tmp_path / "voiceclip.log").read_text(encoding="utf-8")
    assert "boom-startup" in log_text

