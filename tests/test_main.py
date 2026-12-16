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
