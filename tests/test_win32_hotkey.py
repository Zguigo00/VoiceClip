import threading

import pytest

from voiceclip.win32_hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    HotkeyManager,
    parse_hotkey,
)


def test_parse_hotkey_variants() -> None:
    spec = parse_hotkey("alt + space")
    assert spec.modifiers == (MOD_ALT | MOD_NOREPEAT)
    assert spec.vk == 0x20
    assert spec.canonical == "Alt+Space"

    spec2 = parse_hotkey("Ctrl+Shift+F9")
    assert spec2.modifiers == (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT)
    assert spec2.vk == 0x78
    assert spec2.canonical == "Ctrl+Shift+F9"

    spec3 = parse_hotkey("F8")
    assert spec3.modifiers == MOD_NOREPEAT
    assert spec3.vk == 0x77
    assert spec3.canonical == "F8"


@pytest.mark.parametrize("bad", ["", "Alt", "Ctrl+Shift", "Alt+UnknownKey", "Win+Ctrl"])
def test_parse_hotkey_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_hotkey_manager_registers_updates_and_detects_conflict() -> None:
    toggled = threading.Event()
    cancelled = threading.Event()
    m1 = HotkeyManager(on_toggle=toggled.set, on_cancel=cancelled.set)
    m2 = HotkeyManager(on_toggle=lambda: None, on_cancel=lambda: None)
    try:
        assert m1.start("Ctrl+Alt+Shift+F11") is True
        assert m1.is_registered is True
        assert m2.start("Ctrl+Alt+Shift+F11") is False
        assert m2.is_registered is False
        m1.set_cancel_enabled(True)
        m1.set_cancel_enabled(False)
        assert m1.update_hotkey("Ctrl+Alt+Shift+F12") is True
    finally:
        m2.stop()
        m1.stop()


def test_hotkey_manager_start_returns_false_on_invalid_hotkey() -> None:
    mgr = HotkeyManager(on_toggle=lambda: None, on_cancel=lambda: None)
    try:
        assert mgr.start("NotAValidHotkey") is False
        assert mgr.is_registered is False
    finally:
        mgr.stop()

