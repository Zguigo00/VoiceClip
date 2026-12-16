"""Minimal tkinter Settings dialog for hotkey, microphone, idle unload, and autostart."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk
from tkinter import ttk

from voiceclip.audio import AudioDevice
from voiceclip.config import AppConfig
from voiceclip.win32_hotkey import parse_hotkey

HOTKEY_PRESETS = (
    "F2",
    "Alt+Space",
    "Ctrl+Shift+Space",
    "Alt+V",
    "F8",
)

SYSTEM_DEFAULT_MIC = "系统默认"

IDLE_OPTIONS: tuple[tuple[str, int], ...] = (
    ("2 分钟", 2),
    ("5 分钟", 5),
    ("10 分钟", 10),
    ("永不卸载", 0),
)


def _idle_label_for_minutes(minutes: int) -> str:
    for label, val in IDLE_OPTIONS:
        if val == minutes:
            return label
    return f"{minutes} 分钟" if minutes > 0 else "永不卸载"


def _idle_minutes_for_label(label: str) -> int:
    for opt_label, val in IDLE_OPTIONS:
        if opt_label == label:
            return val
    digits = "".join(ch for ch in label if ch.isdigit())
    return int(digits) if digits else 5


def open_settings_dialog(
    parent: tk.Misc,
    current_config: AppConfig,
    devices: list[AudioDevice],
    on_save: Callable[[AppConfig], tuple[bool, str]],
) -> tk.Toplevel:
    """Open the compact Settings window and invoke on_save when the user clicks Save."""
    win = tk.Toplevel(parent)
    win.title("VoiceClip 设置")
    win.resizable(False, False)
    win.attributes("-topmost", True)

    container = ttk.Frame(win, padding=16)
    container.grid(row=0, column=0, sticky="nsew")

    # 1. Global Hotkey
    ttk.Label(container, text="全局快捷键：").grid(row=0, column=0, sticky="w", pady=(0, 8))
    hotkey_var = tk.StringVar(value=current_config.hotkey)
    hotkey_values = list(HOTKEY_PRESETS)
    if current_config.hotkey not in hotkey_values:
        hotkey_values.insert(0, current_config.hotkey)
    hotkey_combo = ttk.Combobox(container, textvariable=hotkey_var, values=hotkey_values, width=26)
    hotkey_combo.grid(row=0, column=1, sticky="ew", pady=(0, 8), padx=(8, 0))

    # 2. Microphone
    ttk.Label(container, text="麦克风设备：").grid(row=1, column=0, sticky="w", pady=(0, 8))
    mic_names = [SYSTEM_DEFAULT_MIC, *[d.name for d in devices]]
    selected_mic = current_config.mic_device or SYSTEM_DEFAULT_MIC
    if selected_mic not in mic_names:
        mic_names.append(selected_mic)
    mic_var = tk.StringVar(value=selected_mic)
    mic_combo = ttk.Combobox(
        container,
        textvariable=mic_var,
        values=mic_names,
        state="readonly",
        width=26,
    )
    mic_combo.grid(row=1, column=1, sticky="ew", pady=(0, 8), padx=(8, 0))

    # 3. Idle auto-unload
    ttk.Label(container, text="空闲卸载模型：").grid(row=2, column=0, sticky="w", pady=(0, 8))
    idle_labels = [label for label, _ in IDLE_OPTIONS]
    cur_idle_label = _idle_label_for_minutes(current_config.idle_unload_minutes)
    if cur_idle_label not in idle_labels:
        idle_labels.append(cur_idle_label)
    idle_var = tk.StringVar(value=cur_idle_label)
    idle_combo = ttk.Combobox(
        container,
        textvariable=idle_var,
        values=idle_labels,
        state="readonly",
        width=26,
    )
    idle_combo.grid(row=2, column=1, sticky="ew", pady=(0, 8), padx=(8, 0))

    # 4. Autostart
    autostart_var = tk.BooleanVar(value=current_config.autostart)
    ttk.Checkbutton(
        container,
        text="开机自动启动（静默常驻托盘）",
        variable=autostart_var,
    ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 8))

    # Inline error feedback
    error_var = tk.StringVar(value="")
    error_label = tk.Label(container, textvariable=error_var, fg="#DC2626", wraplength=320, justify="left")
    error_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))

    def _handle_save() -> None:
        raw_hotkey = hotkey_var.get().strip()
        try:
            canonical = parse_hotkey(raw_hotkey).canonical
        except ValueError as exc:
            error_var.set(str(exc))
            return

        mic_choice = mic_var.get().strip()
        mic_device = None if (not mic_choice or mic_choice == SYSTEM_DEFAULT_MIC) else mic_choice
        new_cfg = AppConfig(
            hotkey=canonical,
            mic_device=mic_device,
            idle_unload_minutes=_idle_minutes_for_label(idle_var.get()),
            autostart=bool(autostart_var.get()),
        )
        ok, err_msg = on_save(new_cfg)
        if not ok:
            error_var.set(err_msg or "保存失败")
            return
        win.destroy()

    btns = ttk.Frame(container)
    btns.grid(row=5, column=0, columnspan=2, sticky="e")
    ttk.Button(btns, text="取消", command=win.destroy).pack(side="right", padx=(8, 0))
    ttk.Button(btns, text="保存", command=_handle_save).pack(side="right")

    win.update_idletasks()
    w = win.winfo_reqwidth()
    h = win.winfo_reqheight()
    sx = win.winfo_screenwidth()
    sy = win.winfo_screenheight()
    win.geometry(f"+{(sx - w) // 2}+{(sy - h) // 2}")
    win.lift()
    win.focus_force()
    return win
