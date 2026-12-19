# 05: Windows 11 + RTX 5070 Ti 本地 GPU ASR 引擎（Demucs + WhisperX 意大利语对齐）

**What to build:** 遵循 `ADR-0002` 实现正式运行环境的高精度本地电影语音识别管线，并在 Windows 11 + RTX 5070 Ti（CUDA 12.8）环境完成端到端实测。在任务端 `local-gpu` 可选依赖组中按 `sys_platform == 'win32'` 条件标记补齐 `demucs` 与 `whisperx` 依赖，在配置中沿用 `ASR_MODEL`、`ASR_DEVICE` 并按需支持 `ASR_COMPUTE_TYPE`（默认 `float16`），模型缓存与下载路径直接尊重标准环境变量（`HF_HOME`、`HF_ENDPOINT`、`TORCH_HOME`）；实现全延迟导入的 `local` ASR Provider——在开启人声分离时先通过 `Demucs` 分离人声去除电影背景配乐与音效，关闭时直接送入提取音轨，再调用 `WhisperX`（`faster-whisper large-v3` + Silero VAD + 意大利语 Wav2Vec2 词级强制对齐）输出高精度词级时间戳，无缝接入既有长句切分、终端进度展示、`Ctrl+C` 取消响应、`Transcript` 本地落盘及落盘后临时分离大音频自动清理流程。

**Blocked by:** 02: 真实音轨提取、cloud ASR 长音频切片识别、长句切分与临时音频清理

**Status:** ready-for-agent

- [x] `demucs` 与 `whisperx` 等本地 GPU/音频分离依赖仅声明在 `local-gpu` 可选依赖组且严格附带 `sys_platform == 'win32'` 标记，macOS Intel 开发机执行工作区依赖同步仍保持快速无错完成
- [x] `local` ASR Provider 中所有 `torch`、`demucs`、`whisperx` 导入均严格位于执行函数内延迟导入；在 macOS 上运行 `mock` 与 `cloud` 模式及所有测试完全不受影响
- [x] 配置沿用 `ASR_MODEL`、`ASR_DEVICE` 并支持 `ASR_COMPUTE_TYPE`（默认 `float16`），不自建模型下载管理器，直接遵循 HuggingFace 与 PyTorch 标准缓存环境变量
- [x] `ASR_PROVIDER=local`（或 `--provider local`）下启用人声分离时先以 `Demucs` 分离人声再由 `WhisperX`（含 Silero VAD 与意大利语词级强制对齐）识别，关闭人声分离时直接识别提取音轨；识别过程上报阶段进度、响应取消信号，并在 `Transcript` 落盘后自动清理人声分离产生的大体积临时文件
- [ ] 在 macOS 上通过 `CliRunner` 与流水线接缝测试验证依赖延迟导入隔离、人声分离开启/关闭分支、取消响应与临时文件清理；在 Windows 11 + RTX 5070 Ti（CUDA 12.8）环境实测 GPU 依赖同步与真实意大利语电影端到端识别精度与时间轴对齐效果（macOS 侧自动化测试已通过，待 Windows 实机验收后勾选）
