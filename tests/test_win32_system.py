from pathlib import Path
import uuid

from voiceclip.win32_system import (
    SingleInstanceMutex,
    build_autostart_command,
    get_autostart,
    set_autostart,
)


def test_single_instance_mutex_blocks_second_acquire_until_released() -> None:
    name = f"Local\\VoiceClipTest_{uuid.uuid4().hex}"
    m1 = SingleInstanceMutex(name)
    m2 = SingleInstanceMutex(name)
    try:
        assert m1.acquire() is True
        assert m2.acquire() is False
        m1.release()
        assert m2.acquire() is True
    finally:
        m1.release()
        m2.release()


def test_autostart_registry_roundtrip_uses_isolated_value() -> None:
    value_name = f"VoiceClipTest_{uuid.uuid4().hex}"
    cmd = build_autostart_command(Path(r"C:\venv\pythonw.exe"), Path(r"C:\voice-clip"))
    assert "pythonw.exe" in cmd and "launch.vbs" not in cmd
    try:
        assert get_autostart(value_name=value_name) is False
        set_autostart(True, command=cmd, value_name=value_name)
        assert get_autostart(value_name=value_name) is True
        set_autostart(False, value_name=value_name)
        assert get_autostart(value_name=value_name) is False
    finally:
        set_autostart(False, value_name=value_name)
