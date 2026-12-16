# VoiceClip

轻量级 Windows 离线语音转文字剪贴板工具。基于 `sherpa-onnx` 与量化版 `SenseVoice-Small (int8)`，支持中英文混说与自动标点，零黑框、免 API Key、空闲自动卸载模型。

## 启动方式

- **日常使用（无黑框静默启动）**：双击 [launch.vbs](launch.vbs)
- **调试查看终端输出**：运行 [launch.cmd](launch.cmd) 或 `uv run python -m voiceclip`

启动后会在 Windows 右下角系统托盘常驻麦克风图标。首次启动如尚未缓存语音模型，会自动从镜像下载约 226MB 的 `SenseVoice-Small (int8)` 模型并显示进度。

## 使用方法

- **开始 / 结束录音**：按全局快捷键（默认 `Alt+Space`，可在托盘“设置”中修改），或**左键点击**托盘图标。
  - 再按一次结束录音，约 0.2~0.5 秒完成转写并自动复制到系统剪贴板，直接 `Ctrl+V` 即可粘贴。
  - 单次上限 30 秒，第 25 秒起会在屏幕底部悬浮条给出倒计时提醒，满 30 秒自动停止并转写复制。
- **取消录音**：录音过程中按 `Esc` 或点击悬浮条上的“取消”，立即放弃本次录音且不修改剪贴板。
- **最近识别历史**：右键托盘 → `最近识别`，可一键重新复制最近 10 条记录（仅保存在内存，退出即清空）。
- **开机自启与轻量内存**：右键托盘 → `设置...`，可切换开机自启（默认关闭）、更换快捷键、选择麦克风、调整空闲自动卸载模型时长（默认 5 分钟后释放模型回落至 ~30–50MB 内存）。

## 数据与日志目录

默认存放于 `%LOCALAPPDATA%\VoiceClip\`（可通过环境变量 `VOICECLIP_DATA_DIR` 覆盖）：

- `models/sense-voice-int8/`：`model.int8.onnx` 与 `tokens.txt`
- `config.json`：用户配置
- `voiceclip.log`：滚动运行日志

## 运行测试

```powershell
uv sync --extra dev
uv run pytest -v
```
