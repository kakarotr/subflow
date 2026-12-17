# 10: Windows 11 + RTX 5070 Ti 本地 GPU ASR 引擎（Demucs + WhisperX 意大利语对齐）

**What to build:** 按 `ADR-0002` 实现正式运行环境的高精度本地电影识别管线。在任务端 `local-gpu` 可选依赖组中按 `sys_platform == 'win32'` 补齐 `Demucs` 与 `WhisperX` 相关依赖；实现全延迟导入的 `local` ASR Provider——依据 `Task` 的人声分离开关决定是否先通过 `Demucs` 分离人声去除背景音乐与音效（默认开启），再调用 `WhisperX`（`faster-whisper large-v3` + Silero VAD + 意大利语 Wav2Vec2 词级强制对齐）产出高精度词级时间戳，并无缝接入现有的长句切分、`Transcript` 落库与临时大音频自动清理流程。

**Blocked by:** 06: 真实音轨提取、cloud ASR 切片识别、长句切分与临时音频自动清理

**Status:** needs-triage

- [ ] 所有新增 GPU/音频模型依赖仅声明于 `local-gpu` 可选组且附带 `sys_platform == 'win32'` 标记，macOS Intel 开发机执行 `pnpm bootstrap` 仍保持秒级无错同步
- [ ] `local` ASR Provider 中所有 `torch`、`demucs`、`whisperx` 导入均严格位于执行函数内延迟导入；在 macOS 上切换 `mock`/`cloud` 模式完全不受影响
- [ ] 启用人声分离时先分离人声再识别，关闭时直接识别提取音轨；识别过程接入词级时间戳强制对齐（意大利语模型）与统一长句切分逻辑，并在 `Transcript` 落库后自动清理人声分离产生的大体积临时音频
- [ ] 识别与人声分离阶段支持向服务端上报进度并响应 `Task` 取消信号
- [ ] 在 macOS 上通过接缝测试验证依赖隔离、开关分支与回调行为；在 Windows 11 + RTX 5070 Ti（CUDA 12.8）环境实测 `sync:gpu` 与真实意大利语电影端到端识别精度与时间轴对齐效果

## Comments

- 2026-12-17: 暂缓执行。Windows 11 + RTX 5070 Ti 本地 GPU ASR（Demucs + WhisperX）改由 `.scratch/worker-cli/` 先行落地与实测，待其完成后再回流接入服务端进度回调与全栈联调。
