"""VoiceClip application entrypoint wiring mutex, tray, HUD, hotkeys, audio, and SenseVoice."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys

from voiceclip.audio import AudioRecorder, list_input_devices
from voiceclip.config import (
    get_data_dir,
    get_models_dir,
    load_config,
    save_config,
    setup_logging,
)
from voiceclip.controller import VoiceClipController
from voiceclip.model_manager import ModelManager
from voiceclip.recognizer import SenseVoiceRecognizer
from voiceclip.tray import VoiceClipTray
from voiceclip.ui_hud import UiHost
from voiceclip.win32_clipboard import set_clipboard_text
from voiceclip.win32_hotkey import HotkeyManager
from voiceclip.win32_system import (
    SingleInstanceMutex,
    build_autostart_command,
    get_autostart,
    set_autostart,
    show_info_box,
)

MUTEX_NAME = "Local\\VoiceClipSingleInstanceMutex"


def _resolve_pythonw() -> Path:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.exists() else exe


def main() -> int:
    """Start VoiceClip as a single-instance Windows tray application."""
    mutex = SingleInstanceMutex(MUTEX_NAME)
    if not mutex.acquire():
        show_info_box("VoiceClip", "VoiceClip 已在后台系统托盘运行。")
        return 0

    try:
        logger = setup_logging()
        logger.info("Starting VoiceClip (python=%s)", sys.executable)
        try:
            cfg = load_config()
            try:
                cfg.autostart = get_autostart()
            except Exception:
                logger.debug("Unable to read HKCU autostart state", exc_info=True)

            model_manager = ModelManager(get_models_dir())
            recognizer = SenseVoiceRecognizer(
                model_paths_provider=model_manager.get_paths,
                idle_timeout_s=float(cfg.idle_unload_minutes) * 60.0,
            )
            recorder = AudioRecorder(device_name=cfg.mic_device)

            controller_ref: list[VoiceClipController] = []
            tray_ref: list[VoiceClipTray] = []

            def _toggle() -> None:
                if controller_ref:
                    controller_ref[0].toggle_recording()

            def _cancel() -> None:
                if controller_ref:
                    controller_ref[0].cancel_recording()

            def _refresh_tray(_arg: object = None) -> None:
                if tray_ref:
                    tray_ref[0].refresh()

            ui = UiHost(on_stop_click=_toggle, on_cancel_click=_cancel)
            hotkeys = HotkeyManager(on_toggle=_toggle, on_cancel=_cancel)

            project_root = Path(__file__).resolve().parents[2]
            autostart_cmd = build_autostart_command(_resolve_pythonw(), project_root)

            controller = VoiceClipController(
                config=cfg,
                config_saver=save_config,
                model_manager=model_manager,
                recognizer=recognizer,
                recorder=recorder,
                clipboard_setter=set_clipboard_text,
                hotkey_manager=hotkeys,
                on_hud=ui.post_hud,
                on_state_change=_refresh_tray,
                on_history_change=_refresh_tray,
                autostart_setter=lambda enabled: set_autostart(enabled, command=autostart_cmd),
            )
            controller_ref.append(controller)

            def _open_settings() -> None:
                ui.post_open_settings(
                    controller.config,
                    list_input_devices(),
                    controller.apply_settings,
                )

            def _open_data_dir() -> None:
                data_dir = get_data_dir()
                data_dir.mkdir(parents=True, exist_ok=True)
                os.startfile(str(data_dir))

            def _quit() -> None:
                logger.info("Quit requested from system tray")
                controller.shutdown()
                if tray_ref:
                    tray_ref[0].stop()
                ui.post_quit()

            tray = VoiceClipTray(
                on_toggle=_toggle,
                on_open_settings=_open_settings,
                on_copy_history=controller.copy_history_item,
                on_clear_history=controller.clear_history,
                on_open_data_dir=_open_data_dir,
                on_quit=_quit,
                get_state=lambda: controller.state,
                get_hotkey=lambda: controller.config.hotkey,
                get_history=lambda: controller.history,
            )
            tray_ref.append(tray)

            tray.start_detached()
            controller.start()
            try:
                ui.run_forever()
            finally:
                controller.shutdown()
                tray.stop()
                logger.info("VoiceClip stopped cleanly")
            return 0
        except Exception as exc:
            logger.exception("Unhandled fatal error in VoiceClip")
            show_info_box(
                "VoiceClip 启动失败",
                f"VoiceClip 运行异常：{exc}\n请查看日志：{get_data_dir() / 'voiceclip.log'}",
            )
            return 1
    finally:
        mutex.release()


if __name__ == "__main__":
    raise SystemExit(main())
