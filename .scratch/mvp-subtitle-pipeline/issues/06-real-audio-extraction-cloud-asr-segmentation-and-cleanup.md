# 06: 真实音轨提取、cloud ASR 切片识别、长句切分与临时音频自动清理

**What to build:** 让系统在 macOS Intel 开发机上即可对真实意大利语电影跑通从音轨提取到高质量 `Transcript` 落库的完整识别阶段。任务端依据所选 `Audio Track` 索引调用 `ffmpeg` 抽取 16kHz 单声道音频；实现 `cloud` 模式 ASR Provider（基于 OpenAI 兼容 Whisper 协议，默认对接 Groq `whisper-large-v3`，固定识别语言为 `it`，并对超长音频自动切片与全局时间戳还原）；在 ASR 完成后、回调落库前按标点或停顿将超长片段（如 > 7 秒）拆分为适合单屏观影的 `Subtitle Segment`；服务端确认 `Transcript` 落库后自动删除该 `Task` 的大体积临时音频文件（提取或识别失败时保留便于排查）。

**Blocked by:** 04: 本地媒体目录浏览与 Audio Track 探测（ffprobe）, 05: 运行中 Task 手动取消与任务删除清理

**Status:** needs-triage

- [ ] 任务端按指定 `Audio Track` 索引提取 16kHz 单声道音频，并在提取阶段支持响应取消信号中止 `ffmpeg` 进程与上报阶段进度
- [ ] `ASR_PROVIDER=cloud` 使用 OpenAI 兼容 Whisper 接口识别意大利语音频，超过单次体积/时长限制的长音频自动切分并准确拼接全局时间戳
- [ ] ASR 产出结果在落库前经长句切分处理，超过时长或字数阈值的长片段按标点/停顿拆分为合理长度的 `Subtitle Segment`
- [ ] 服务端确认 `Transcript` 成功落库后，任务端自动清理该 `Task` 的大体积临时 WAV 音频文件；若提取或识别失败则保留临时文件以供排错
- [ ] 任务端接缝测试覆盖：长音频切片时间戳偏移拼接、长句切分规则、提取/识别取消响应、以及成功落库后自动清理与失败保留行为

## Comments

- 2026-12-17: 暂缓执行。Worker 核心能力（音轨提取、cloud ASR 切片识别、长句切分与临时音频清理）改由 `.scratch/worker-cli/` 先行落地，待其完成后再回流收敛服务端回调与全栈联调部分。
