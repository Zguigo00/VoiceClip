# VoiceClip

轻量级 Windows 离线语音转文字剪贴板工具。不想打字时随时一键开口说话，支持**中英文混说与自动标点**，说完后约 0.2~0.5 秒自动将文字写入系统剪贴板，随手 `Ctrl+V` 即可粘贴到任意应用。

基于 [`sherpa-onnx`](https://github.com/k2-fsa/sherpa-onnx) 与官方量化版 **SenseVoice-Small (`2024-07-17 int8`)**，无需 PyTorch / CUDA，无需 Electron / 浏览器内核，免 API Key，完全离线运行。

---

## 核心特性

- **100% 本地离线免费**：首次自动下载约 228 MB 量化模型后即可断网运行，无需注册账号或配置 API Key，语音数据不离开本机。
- **中英混说 + 自动标点（ITN）**：专为中文及中英文混说场景优化，自动添加标点符号并规范化数字（如“下午3点”）。
- **真正轻量、按需唤醒**：
  - 无黑框、无厚重主窗口，平时静默常驻 Windows 系统托盘，空闲 CPU 占用 0%。
  - 开始录音的同时后台异步加载模型，减少等待；连续空闲 **5 分钟**（可调）后自动释放模型并触发 GC，常驻内存回落至约 50 MB 左右。
  - 录音音频全程仅保存在内存中，不在硬盘残留临时 `.wav` 文件。
- **不抢焦点的原生 Windows 交互**：
  - 使用 Win32 原生 `RegisterHotKey` 注册全局快捷键，无需管理员权限、不使用低级键盘钩子。
  - 屏幕底部悬浮状态条采用 `WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`，弹出和点击按钮时**绝不抢占当前窗口的输入焦点**，转写完成后直接 `Ctrl+V` 即可粘贴。
- **防误触与日常兜底**：
  - 录音短于 0.3 秒、纯静音/麦克风静音或未识别出有效文字时，**绝不覆盖**剪贴板中原有内容。
  - 剪贴板短暂被其他程序锁定时自动重试；即便写入失败，识别结果也会保留在托盘“最近识别”中不丢失。
  - 托盘保留最近 **10 条**识别记录（仅存内存、退出即清空），防止剪贴板被覆盖后找不回来。
  - 单实例互斥锁（`CreateMutexW`），重复启动不会产生冲突进程。

---

## 环境要求

- **操作系统**：Windows 10 / 11（64 位 `x86_64`）
- **Python**：Python 3.11 及以上（推荐使用 [`uv`](https://docs.astral.sh/uv/) 自动管理虚拟环境与 Python 版本）
- **硬件**：普通多核 CPU 即可流畅运行（无需独立显卡），需配备可用麦克风
- **磁盘空间**：依赖约 40 MB + 首次下载语音模型约 228 MB

---

## 快速开始

### 1. 克隆并安装依赖

使用 `uv`（推荐）：

```powershell
git clone https://github.com/Zguigo00/VoiceClip.git
cd VoiceClip
uv sync
```

> 如果使用标准 `pip`：
> ```powershell
> python -m venv .venv
> .\.venv\Scripts\pip.exe install -e .
> ```

### 2. 启动 VoiceClip

- **日常使用（推荐，无控制台黑框）**：直接双击项目根目录下的 [`launch.vbs`](launch.vbs)（可右键创建快捷方式放到桌面或任务栏）。
- **终端调试启动**：双击 [`launch.cmd`](launch.cmd)，或在终端运行：
  ```powershell
  uv run python -m voiceclip
  ```

启动后，Windows 右下角系统托盘会出现一个深蓝色麦克风图标（如果被系统折叠，点右下角 `^` 图标即可看到，可拖拽到任务栏常驻显示）。

### 3. 首次自动下载模型

首次启动时若本地尚未缓存模型，VoiceClip 会在后台自动下载 `SenseVoice-Small (2024-07-17 int8)`（约 228 MB），并在屏幕底部悬浮条实时展示下载进度。下载器内置多源自动回退与完整性校验：

1. `hf-mirror`（国内镜像直链）
2. `Hugging Face` 官方直链
3. `GitHub Releases` 官方压缩包（`.tar.bz2`）

下载完成后提示就绪，此后即可完全离线使用。

---

## 使用指南

### 基本交互流程

1. **开始录音**：在任意软件中按下全局快捷键（默认 **`F2`**），或**左键点击**右下角托盘图标。
2. **说话**：直接自然说出中文或中英文混合句子，屏幕底部会出现轻量无焦点悬浮条与实时音量条。
3. **结束并自动复制**：再次按下 **`F2`**（或左键点托盘图标 / 点击悬浮条上的“结束”），约 0.2~0.5 秒转写完成并自动复制到系统剪贴板，悬浮条短暂显示已复制的文字预览后自动隐藏。
4. **粘贴使用**：在当前窗口直接按 `Ctrl+V` 即可。

悬浮状态条示意：

```text
下载模型：  [ ⬇ 正在下载语音模型 45%... ]
唤醒引擎：  [ ⏳ 正在唤醒语音引擎... ]
录音中：    [ ● 录音中 00:04  ▆▄▇▃  结束  取消 ]
临近上限：  [ ● 录音中 00:26 · 还剩 4s  ▆▄▇▃  结束  取消 ]
转写中：    [ ⏳ 正在转写... ]
已完成：    [ ✓ 已复制：下午3点我们开个 code review 会议。 ]   (2.5秒后自动隐藏)
空/异常：   [ ! 未检测到有效语音 ]                              (3.5秒后自动隐藏，不改剪贴板)
```

### 快捷键与操作一览

| 操作 | 默认方式 | 说明 |
|---|---|---|
| 开始 / 结束录音 | `F2` 或左键点托盘图标 | 切换式开关（Toggle）；可在设置中自定义快捷键 |
| 取消本次录音 | 录音中按 `Esc` 或点悬浮条“取消” | 仅在录音期间动态注册 `Esc`，平时不影响其他软件；取消后不修改剪贴板 |
| 单次最长录音 | 30 秒自动结束 | 第 25 秒起悬浮条显示倒计时提示，满 30 秒自动停止并转写复制 |
| 重新复制历史 | 右键托盘 → `最近识别` | 保留最近 10 条（仅内存存储，退出软件自动清空），点击任意一条立刻复制 |
| 修改设置 | 右键托盘 → `设置...` | 更改快捷键、选择麦克风、设置空闲卸载时长、开关开机自启 |
| 查看模型与日志 | 右键托盘 → `打开数据目录` | 直接打开 `%LOCALAPPDATA%\VoiceClip` |
| 退出程序 | 右键托盘 → `退出` | 释放热键、卸载模型、清空内存历史并退出 |

### 设置项说明

右键托盘 → `设置...` 可调整以下选项（实时生效并写入 `config.json`）：

- **全局快捷键**：内置常用预设（`F2`、`Alt+Space`、`Ctrl+Shift+Space`、`Alt+V`、`F8`），也支持手动输入组合键（如 `Ctrl+Alt+S`、`Shift+F9`）。如果目标热键已被其他软件占用，会就地提示并保留原快捷键。
- **麦克风设备**：默认跟随“系统默认”；也可指定具体外接麦克风。若指定的麦克风下次被拔出，录音时会自动回退到系统默认设备。
- **空闲卸载模型**：可选 `2 分钟`、`5 分钟`（默认）、`10 分钟` 或 `永不卸载`。
- **开机自动启动**：默认关闭；勾选后写入当前用户注册表 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`（指向 `.venv\Scripts\pythonw.exe -m voiceclip`，无需管理员权限）。

---

## 数据目录与配置

所有运行数据默认存放在 `%LOCALAPPDATA%\VoiceClip\`（可通过环境变量 `VOICECLIP_DATA_DIR` 指定其他目录）：

```text
%LOCALAPPDATA%\VoiceClip\
├── config.json                      # 用户配置（JSON 格式，损坏时自动恢复默认值）
├── voiceclip.log                    # 滚动运行日志（单文件上限 1MB，最多保留 3 份）
└── models\
    └── sense-voice-int8\
        ├── model.int8.onnx          # SenseVoice-Small (2024-07-17) INT8 量化模型
        └── tokens.txt               # 词表文件
```

`config.json` 示例：

```json
{
  "hotkey": "F2",
  "mic_device": null,
  "idle_unload_minutes": 5,
  "autostart": false
}
```

### 离线 / 手动放置模型

如果目标电脑完全无外网，可在有网环境下载 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` 中的两个文件：

- `model.int8.onnx`
- `tokens.txt`

将其放入 `%LOCALAPPDATA%\VoiceClip\models\sense-voice-int8\` 后启动 VoiceClip，程序会自动识别本地文件并跳过下载。

---

## 项目结构

```text
VoiceClip/
├── pyproject.toml                   # 项目元数据与轻量依赖清单（sherpa-onnx, sounddevice, numpy, pystray, Pillow）
├── launch.vbs                       # Windows 无黑框静默启动脚本（调用 .venv\Scripts\pythonw.exe）
├── launch.cmd                       # 带终端输出的调试启动脚本
├── docs/superpowers/
│   ├── specs/                       # 设计规格文档
│   └── plans/                       # 分步实现计划
├── src/voiceclip/
│   ├── __main__.py                  # 程序入口：单实例互斥、日志、组装与生命周期管理
│   ├── config.py                    # 路径解析、config.json 原子读写与损坏恢复、滚动日志
│   ├── win32_system.py              # CreateMutexW 单实例、HKCU 开机自启、原生消息框
│   ├── win32_clipboard.py           # 64 位安全 Win32 CF_UNICODETEXT 剪贴板读写与占用重试
│   ├── win32_hotkey.py              # 热键解析与独立 Win32 RegisterHotKey 消息线程
│   ├── audio.py                     # 纯内存 16kHz 录音器（支持原生采样率自动回退与重采样）
│   ├── model_manager.py             # 模型校验与原子化多源镜像下载器
│   ├── recognizer.py                # SenseVoiceRecognizer 封装、标签清理与安全空闲卸载
│   ├── controller.py                # 核心状态机（静音门控、30s 上限、并发序列化、历史记录）
│   ├── ui_hud.py                    # 单线程 Tk 宿主与无焦点置顶悬浮状态条
│   ├── ui_settings.py               # 轻量设置弹窗
│   └── tray.py                      # pystray 系统托盘图标与动态历史菜单
└── tests/                           # 覆盖全部模块的单元测试、集成测试与真实模型端到端测试
```

---

## 开发与测试

安装开发依赖并运行完整测试套件（包含单元测试、并发/异常回归测试以及真实 SenseVoice 模型端到端验证）：

```powershell
uv sync --extra dev
uv run pytest -v
```

仅运行快速单元测试（跳过真实模型端到端测试）：

```powershell
uv run pytest -v -k "not e2e"
```

---

## 常见问题排查

- **按快捷键没反应 / 提示“快捷键已被占用”**
  - 部分软件（如 PowerToys、uTools、IDE 或屏幕录制工具）可能占用了同一全局热键。右键托盘 → `设置...` 更换其他按键（如 `F8`、`Ctrl+Shift+Space`、`Alt+V`）即可。
- **启动后没在任务栏看到图标**
  - Windows 11 默认将新托盘图标收进右下角的 `^`（显示隐藏的图标）菜单中，点开后将麦克风图标拖到任务栏即可常驻。
- **麦克风或蓝牙耳机无法以 16kHz 打开**
  - 内置录音器会自动尝试设备默认采样率及 48kHz / 44.1kHz，并在内存中自动重采样至 16kHz 供模型识别；若仍异常可右键托盘 → `打开数据目录` 查看 `voiceclip.log`。
- **为什么只复制到剪贴板，不自动粘贴？**
  - 刻意设计为仅写入剪贴板，避免在终端、IDE 或误切窗口时自动触发 `Ctrl+V` 造成误输入；需要时随手按 `Ctrl+V` 即可。

---

## 致谢与文档

- 语音识别推理引擎：[k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
- 离线语音模型：[FunAudioLLM/SenseVoiceSmall](https://github.com/FunAudioLLM/SenseVoice)（`sherpa-onnx` INT8 量化导出）
- 设计文档与实现计划：[设计文档](docs/superpowers/specs/2026-12-16-voice-clip-design.md) · [实现计划](docs/superpowers/plans/2026-12-16-voice-clip.md)

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

