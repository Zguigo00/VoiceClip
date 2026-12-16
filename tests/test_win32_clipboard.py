import pytest

from voiceclip import win32_clipboard
from voiceclip.win32_clipboard import ClipboardError, get_clipboard_text, set_clipboard_text


def test_clipboard_roundtrip_mixed_chinese_english() -> None:
    sample = "下午三点开个 sync meeting，别忘了 PR review！"
    previous = ""
    try:
        previous = get_clipboard_text()
    except ClipboardError:
        pass
    try:
        set_clipboard_text(sample)
        assert get_clipboard_text() == sample
    finally:
        try:
            set_clipboard_text(previous)
        except ClipboardError:
            pass


def test_set_clipboard_retries_when_initially_locked(monkeypatch) -> None:
    attempts = {"count": 0}
    real_open = win32_clipboard._open_clipboard

    def flaky_open() -> bool:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return False
        return real_open()

    previous = ""
    try:
        previous = get_clipboard_text()
    except ClipboardError:
        pass
    monkeypatch.setattr(win32_clipboard, "_open_clipboard", flaky_open)
    try:
        set_clipboard_text("retry-ok", retries=5, retry_delay_s=0.005)
        assert attempts["count"] == 3
        monkeypatch.setattr(win32_clipboard, "_open_clipboard", real_open)
        assert get_clipboard_text() == "retry-ok"
    finally:
        monkeypatch.setattr(win32_clipboard, "_open_clipboard", real_open)
        try:
            set_clipboard_text(previous)
        except ClipboardError:
            pass


def test_set_clipboard_raises_when_permanently_locked(monkeypatch) -> None:
    monkeypatch.setattr(win32_clipboard, "_open_clipboard", lambda: False)
    with pytest.raises(ClipboardError):
        set_clipboard_text("fail", retries=2, retry_delay_s=0.001)
