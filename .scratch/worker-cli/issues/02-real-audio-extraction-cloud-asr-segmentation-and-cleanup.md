# 02: 真实音轨提取、cloud ASR 长音频切片识别、长句切分与临时音频清理

**What to build:** 让 macOS Intel 开发机可直接通过 `subflow run` 对真实意大利语电影跑通从选定 `Audio Track` 提取到高质量 `Transcript` 本地落盘的完整识别链路。依据推荐或 `--track` 指定的 `Audio Track` 原始流索引调用 `ffmpeg` 抽取 16kHz 单声道音频，并支持通过取消令牌中止运行中的 `ffmpeg` 子进程；将云端 ASR 配置与示例环境变量统一对齐为 `ASR_CLOUD_BASE_URL`、`ASR_CLOUD_API_KEY`、`ASR_CLOUD_MODEL`（移除未使用的旧云端密钥配置），实现 OpenAI 兼容 Whisper 协议的 `cloud` Provider（默认对接 Groq `whisper-large-v3`，固定识别语言 `it`，对超过单次上传体积上限的长音频按静音检测或兜底固定时长切分为 ≤ 20MB 单声道切片并精确还原全局时间戳）；在 `mock` 或 `cloud` 模式下默认自动跳过人声分离并在终端提示而不阻塞；在 `Transcript` 落盘前统一执行超长片段的长句切分；`Transcript` 安全写入本地状态 JSON 后自动删除该任务临时目录中的大体积音频文件（若在识别落盘前失败或中止则保留以便排查）。

**Blocked by:** 01: CLI 基础骨架、流水线 Sink 解耦、probe/list 与 mock 端到端闭环（Tracer Bullet）

**Status:** done

- [x] 任务端按推荐或 `--track` 指定的 `Audio Track` 原始流索引调用 `ffmpeg` 抽取 16kHz 单声道音频，并在提取阶段上报进度且响应取消信号中止外部子进程
- [x] 云端 ASR 环境变量统一对齐为 `ASR_CLOUD_BASE_URL`、`ASR_CLOUD_API_KEY`、`ASR_CLOUD_MODEL`（移除未使用的旧云端密钥配置）；`ASR_PROVIDER=cloud` 使用 OpenAI 兼容 Whisper 协议识别意大利语音频，超长音频自动切分为 ≤ 20MB 切片并按各片起始偏移准确还原全局时间戳
- [x] 在 `mock` 或 `cloud` 模式下即便默认开启人声分离，也会自动跳过人声分离并在终端给出清晰提示，不因未安装 `demucs` 报错阻塞
- [x] 所有 ASR 产出的识别结果在写入本地状态 JSON 前均经统一长句切分，按词/句级时间戳在标点或停顿处将超长片段（如超过 7 秒或字数超阈值）拆分为适合单屏观影的 `Subtitle Segment`
- [x] `Transcript` 成功落盘本地状态 JSON 后自动清理该任务临时目录中的大体积音频文件；提取或识别失败/中断时保留临时文件供排错，且在下次 `--force` 重跑时覆盖清理
- [x] 通过 `CliRunner` 与既有 FastAPI 集成测试覆盖音轨提取取消、长音频切片时间戳偏移拼接、长句切分规则、非 `local` 自动跳过人声分离、以及落盘后自动清理与失败保留行为，全部检查与测试通过

## Comments

- 2026-12-19：完成 Ticket #2（真实音轨提取、`cloud` ASR 长音频切片识别、统一长句切分与临时音频清理）。云端配置对齐为 `ASR_CLOUD_BASE_URL` / `ASR_CLOUD_API_KEY` / `ASR_CLOUD_MODEL` 并同步 `.env.example` 与 `README.md`；在 `pipeline/audio.py` 实现 `ffmpeg` 16kHz 单声道音轨提取、实时进度上报与 `TaskCancellationToken` 子进程中止联动；在 `asr/cloud.py` 实现 OpenAI 兼容 Whisper 协议 `CloudASRProvider`（支持 >20MB 长音频静音/固定时长切片、超限二分兜底、全局毫秒时间戳偏移还原与词级时间戳归属）；新增 `pipeline/segmentation.py` 对所有 ASR 输出执行统一长句切分（词级标点/停顿优先，句级标点/字符比例线性插值兜底）；串联 `pipeline/runner.py` 与 `cli/main.py` 实现 `Transcript` 落盘后自动清理临时目录、失败/中断保留以及 `--force` 重跑覆盖清理。验证结果：`uv run --directory apps/worker ruff check .`、`ruff format --check .` 与 `pytest`（59 passed）全部通过。
