from PIL import Image

from voiceclip.controller import AppState, HistoryEntry
from voiceclip.tray import VoiceClipTray, build_tray_icon_image
from voiceclip.ui_hud import format_elapsed, truncate_preview


def test_hud_formatting_helpers() -> None:
    assert format_elapsed(0.0) == "00:00"
    assert format_elapsed(4.9) == "00:04"
    assert format_elapsed(30.0) == "00:30"
    assert truncate_preview("短句", max_chars=10) == "短句"
    assert truncate_preview("这是一句非常长非常长需要被截断的预览文本", max_chars=8) == "这是一句非常长…"
    assert len(truncate_preview("这是一句非常长非常长需要被截断的预览文本", max_chars=8)) == 8


def test_tray_icon_differs_between_idle_and_recording() -> None:
    idle_img = build_tray_icon_image(recording=False)
    rec_img = build_tray_icon_image(recording=True)
    assert isinstance(idle_img, Image.Image) and idle_img.size == (64, 64)
    assert isinstance(rec_img, Image.Image) and rec_img.size == (64, 64)
    assert idle_img.tobytes() != rec_img.tobytes()


def test_tray_menu_builds_dynamic_history_and_toggle_label() -> None:
    copied_indices: list[int] = []
    tray = VoiceClipTray(
        on_toggle=lambda: None,
        on_open_settings=lambda: None,
        on_copy_history=copied_indices.append,
        on_clear_history=lambda: None,
        on_open_data_dir=lambda: None,
        on_quit=lambda: None,
        get_state=lambda: AppState.IDLE,
        get_hotkey=lambda: "Alt+Space",
        get_history=lambda: [HistoryEntry("测试文本 A", 1.0), HistoryEntry("Test B", 2.0)],
    )
    items = list(tray.build_menu_items())
    labels = [item.text for item in items if hasattr(item, "text")]
    assert any("Alt+Space" in lbl and "开始录音" in lbl for lbl in labels)
    assert any("最近识别" in lbl for lbl in labels)
    assert any("设置" in lbl for lbl in labels)
    assert any("退出" in lbl for lbl in labels)
