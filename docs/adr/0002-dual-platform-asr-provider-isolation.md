---
status: accepted
---

# 双平台 ASR Provider 抽象与 `local-gpu` 条件依赖隔离

SubFlow 在 macOS Intel（无 NVIDIA GPU，且新版 PyTorch 不再提供 macOS x86_64 预编译 wheel）上开发，但在 Windows 11 + RTX 5070 Ti（Blackwell / CUDA 12.8）上正式运行本地高精识别。我们决定在 `apps/worker` 中将语音识别抽象为统一的 `ASRProvider` 接口并通过根目录 `.env` 的 `ASR_PROVIDER`（`mock` / `cloud` / `local`）切换；所有本地 GPU 依赖（`torch`、`torchaudio`、`faster-whisper` 及后续 `whisperx` / `demucs`）仅放入 `pyproject.toml` 的 `local-gpu` 可选组、附加 `sys_platform == 'win32'` 标记并指向 `pytorch-cu128` 源，同时在本地识别实现中采用函数内延迟导入。

## Considered Options

- **使用 Docker + WSL2 统一运行环境**：在 Windows 本地处理数十 GB 电影文件时，跨 WSL2 挂载路径 I/O 损耗大且 GPU 透传配置繁琐，对纯个人本地工具得不偿失。
- **将 PyTorch / WhisperX 列为默认依赖**：会导致 macOS Intel 开发机执行 `uv sync` 直接解析失败，迫使每次改动都必须推到 Windows 机器才能跑通开发流程。

## Consequences

- macOS Intel 开发机可执行 `pnpm bootstrap` 秒级装完轻量依赖，使用 `mock` 或 `cloud`（OpenAI 兼容 Whisper / Groq 等）完成 95% 的全栈联调，切换回 Windows 5070 Ti 运行本地模型时业务代码零修改。
- 本地 GPU 依赖（`torch`、`whisperx`、`demucs`）禁止在模块顶层导入，必须在 `local` Provider 实际执行路径中延迟导入；Windows 运行机首次部署需额外执行 `pnpm --filter @subflow/worker sync:gpu`。
