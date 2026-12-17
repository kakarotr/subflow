# SubFlow Worker CLI：独立意大利语电影中文字幕命令行流水线

Status: ready-for-agent

## Problem Statement

在推进 SubFlow 全栈 MVP 的过程中，音视频提取、双平台语音识别、长句切分、上下文感知翻译与纯中文 `.srt` 排版是决定最终字幕质量的核心价值链；如果严格按全栈垂直切片同步推进服务端与网页端，不仅会拉长验证真实意大利语电影字幕效果的反馈周期，也让开发者难以先在 macOS 联调 `cloud` 管线并尽早到 Windows 11 + RTX 5070 Ti 上实测本地 GPU 识别精度。

与此同时，如果临时拼凑一套与现有任务端脱节的一次性脚本，又会导致后续回归全栈时重复实现流水线、破坏已完成的 FastAPI 接口与测试，且在没有服务端数据库的情况下容易丢失高成本语音识别产出的 `Transcript`、无法支持翻译断点续翻或修改 `Movie Context` 后免重跑识别的重译。

## Solution

在任务端构建一套非交互式命令行工具 `subflow`（基于 `typer` 与 `rich`），让用户无需启动服务端与前端即可直接在终端针对本地意大利语电影发起完整 `Task`，实时查看阶段进度并直接产出可播放的纯中文 `Subtitle`（`<电影原名>.zh.srt`）。

系统将音轨提取、双平台 ASR（`mock` / `cloud` / `local`）、长句切分、上下文感知分批翻译与纯中文 `.srt` 生成统一收敛为与传输层解耦的核心流水线，通过可插拔的进度与状态上报接口同时支撑 CLI 与既有 FastAPI HTTP 回调；CLI 模式严格不直连 SQLite，而是通过本地数据目录下的轻量 JSON 状态文件持久化 `Transcript`、已翻批次与 `Movie Context`，完整支持音轨探测（`probe`）、一键执行（`run`）、断点续翻（`resume`）、覆盖重译（`retranslate`）与本地任务列表查看（`list`）。

## User Stories

1. 作为本地观影用户，我希望在终端执行 `subflow probe <电影路径>` 以清晰表格查看电影容器中的所有 `Audio Track`（含索引、编码、语言标签、标题、声道与默认标记）及系统推荐的意大利语轨道索引，以便快速确认目标音轨。
2. 作为本地观影用户，我希望直接执行 `subflow run <电影路径>` 即可自动选中推荐的意大利语 `Audio Track` 并端到端完成音轨提取、语音识别、长句切分、中文翻译与纯中文 `.srt` 导出，以便一键挂机生成字幕而不卡在交互式终端问答上。
3. 作为本地观影用户，我希望在执行 `subflow run` 时支持通过 `--track <index>` 显式指定 `Audio Track`，以便在多条意大利语轨道或无语言标签容器中精确选轨。
4. 作为本地观影用户，我希望在执行 `subflow run` 时支持通过 `--provider mock|cloud|local` 与 `--vocal-separation` / `--no-vocal-separation` 临时覆盖 `.env` 中的默认配置，以便无需反复编辑配置文件即可按场景切换引擎与人声分离开关。
5. 作为本地观影用户，我希望通过 `--context <文件路径>` 传入 `Movie Context`（同时兼容结构化 `.json` 文件和随手编写的 `.txt`/`.md` 纯文本背景说明），并支持通过 `--title <片名>` 快捷指定或覆盖片名，以便让翻译阶段保持角色称谓、语气与专有名词一致。
6. 作为本地观影用户，我希望 CLI 默认将生成的纯中文 `Subtitle` 直接输出到电影同目录并命名为 `<电影原名>.zh.srt`，同时允许通过 `-o/--output` 自定义输出路径，以便生成完毕后播放器即可自动加载。
7. 作为本地观影用户，我希望当目标 `.srt` 文件已存在且我未传入 `--force` 时，CLI 在启动耗时音轨提取或消耗翻译 Token 之前就立即报错退出，以便既防止误覆盖已有满意字幕，又避免白白浪费时间与费用。
8. 作为本地观影用户，我希望 CLI 将每次任务的 `Transcript`、已翻译的 `Subtitle Segment` 批次、`Movie Context` 与任务元数据持久化为本地数据目录下的 JSON 状态文件（不触碰 SQLite），以便脱离服务端也能可靠保存中间成果。
9. 作为本地观影用户，我希望同一部电影本地已存在完成识别的状态文件时，再次误执行 `subflow run` 会默认拒绝覆盖并提示改用 `resume` 或 `retranslate`（仅显式传入 `--force` 时才重跑识别覆盖旧状态），以便保护高成本的语音识别结果不被误删。
10. 作为本地观影用户，我希望在终端通过 `subflow list` 查看所有本地已保存的任务状态（片名、源文件路径、当前阶段、已翻译进度与状态文件路径），以便随时掌握可恢复或可重译的历史影片。
11. 作为本地观影用户，我希望在翻译阶段因网络波动、配额耗尽或手动中断而未完成时，通过 `subflow resume <原视频路径或状态文件路径>` 仅补翻尚未有中文译文的剩余 `Subtitle Segment` 并导出 `.srt`，绝不重跑语音识别或已成功翻译的批次。
12. 作为本地观影用户，我希望如果某个任务的所有 `Subtitle Segment` 其实都已经完成翻译（例如上次仅在最后写出 `.srt` 阶段失败），执行 `subflow resume` 能直接跳过 LLM 请求并完成 `.srt` 导出。
13. 作为本地观影用户，我希望在拿到初版字幕后如果不满意译名或切换了更强的翻译模型，可以通过 `subflow retranslate <原视频路径或状态文件路径>` 直接复用本地 `Transcript` 清空并全量重译，既支持传入新的 `--context`/`--title` 更新背景信息，也支持不传新上下文而沿用原 `Movie Context` 重跑。
14. 作为本地观影用户，我希望使用状态文件路径执行 `resume` 或 `retranslate` 时不强校验原视频文件仍停留在原路径，以便在移动或归档电影文件后仍能继续翻译与导出字幕。
15. 作为本地观影用户，我希望在终端实时看到带阶段提示与百分比的彩色进度输出，并在运行中按下 `Ctrl+C` 时能够安全中止 `ffmpeg` 子进程或在识别/翻译批次边界退出、保留已成功写入的译文批次并以标准中断退出码退出，以便随时中断并在之后无缝续翻。
16. 作为本地观影用户，我希望系统在语音识别完成后对超长语音片段按标点或停顿切分为适合单屏观影的 `Subtitle Segment`，并在 `Transcript` 安全落盘到本地状态文件后自动清理该任务产生的大体积临时音轨与人声分离文件（若在识别落盘前失败则保留便于排错）。
17. 作为本地观影用户，我希望翻译阶段按 30–50 条 `Subtitle Segment` 分批附带前 5 条已译对照作为滑动上下文调用兼容 OpenAI 协议的云端 LLM，严格校验返回序号完整性、单批异常自动重试最多 3 次，且单条译文按每行不超过 22 个汉字、最多 2 行自然断行，最终导出纯中文 UTF-8 `.srt`。
18. 作为开发者，我希望在 macOS Intel 开发机上无需安装任何 GPU 或 `demucs` 依赖，通过 `mock` 或 `cloud`（OpenAI 兼容 Whisper 协议、自动对超长音频切片并偏移还原全局时间戳）即可完整跑通 CLI 全链路，且在 `mock`/`cloud` 模式下自动跳过人声分离并给出提示而不报错阻塞。
19. 作为开发者，我希望切换到 Windows 11 + RTX 5070 Ti（CUDA 12.8）运行机后，按条件依赖同步 GPU 依赖并通过 `.env` 或 `--provider local` 即可无缝启用 `Demucs`（可选人声分离）+ `WhisperX`（`faster-whisper large-v3` + Silero VAD + 意大利语词级强制对齐）执行高精度本地识别。
20. 作为开发者，我希望在完整实现 CLI 的同时，任务端原有的 FastAPI HTTP 路由（健康检查、音轨探测、任务创建与取消）及既有自动化测试全程保持通过，以便后续回归全栈集成时直接复用核心流水线而零返工。

## Implementation Decisions

- **领域术语与架构边界（遵守领域词汇表、`ADR-0001` 与 `ADR-0002`）**：
  - 全链路严格使用规范术语：`Task`、`Audio Track`、`Transcript`、`Subtitle Segment`、`Movie Context`、`Subtitle`。
  - CLI 模式严格零 SQLite 直连，所有本地状态与临时文件仅落在本地数据目录下，不跨边界触碰服务端数据库。
  - 延续双平台 ASR 抽象与条件依赖隔离：所有本地 GPU 与音频分离依赖仅声明在 `local-gpu` 可选依赖组且附带 Windows 平台条件标记，并在执行路径内严格延迟导入。
- **核心流水线与传输层解耦**：
  - 将任务端的进度上报、`Transcript` 落盘、分批译文落盘与终态记录统一抽象为可插拔的 Reporter / Sink 契约（在既有回调协议上演进），使核心流水线模块（音轨提取、ASR、长句切分、分批翻译、断行与 `.srt` 生成）完全独立于 FastAPI 与 CLI。
  - CLI 入口装配终端进度与本地状态 Sink（基于 `rich` 展示阶段与进度条，同时将 `Transcript` 与逐批译文实时落盘到状态 JSON）；FastAPI 入口继续装配既有 HTTP 回调客户端，全程保持已有 HTTP 接口与测试绿灯。
- **CLI 框架、打包与启动入口**：
  - 在任务端引入 `typer` 与 `rich` 两个纯 Python 跨平台依赖。
  - 将任务端调整为可安装的本地 Python 包并注册 `subflow` 命令行入口，同时在仓库根目录提供便捷的包管理调用脚本，方便在 macOS 与 Windows 上统一执行。
- **子命令与高频参数契约**：
  - 提供五个非交互式子命令：`probe <video>`、`run <video>`、`resume <target>`、`retranslate <target>` 与 `list`，不单独拆出独立的 `export` 子命令（执行完成后直接导出 `.srt`）。
  - `run` 支持高频参数覆盖：`--track <index>`（覆盖自动推荐的意大利语 `Audio Track`）、`--provider mock|cloud|local`、`--vocal-separation` / `--no-vocal-separation`、`-o/--output <path>`、`--context <file>`、`--title <name>`、`--force`。
  - `resume` 与 `retranslate` 支持 `-o/--output <path>` 与 `--force`；`retranslate` 额外支持 `--context <file>` 与 `--title <name>`。
  - 其余底层参数（API Key、Base URL、模型名、设备等）统一由根目录 `.env` 管理，不在 CLI 暴露冗余参数。
- **本地状态存储、任务定位与临时文件清理**：
  - 本地状态统一存放于配置数据目录下的独立 CLI 任务子目录，按「规范化电影名 + 源视频绝对路径短哈希」建立单影片独立工作目录，内部维护任务状态 JSON（保存源路径、所选 `Audio Track` 元信息、`Movie Context`、当前阶段与进度、全量 `Subtitle Segment` 列表、默认输出路径与最近更新时间）以及子目录存放临时音轨文件。
  - `resume` 与 `retranslate` 的 `<target>` 参数同时支持传入原电影文件路径（自动计算并定位对应状态 JSON）或直接传入状态 JSON 文件路径；通过状态文件路径定位时不强制要求原视频仍存在于原路径。
  - 重复 `run` 保护：若目标影片已存在包含 `Transcript` 的状态 JSON，再次运行 `run` 默认拒绝覆盖并提示用户改用 `resume` 或 `retranslate`，仅在显式传入 `--force` 时重新执行音轨提取与识别并覆盖状态。
  - 临时文件清理：在 `Transcript` 成功写入状态 JSON 后立即自动删除该任务临时目录中的大体积音频与人声分离文件；若在识别落盘前失败或被中止，则保留临时目录便于排查（下次 `--force` 重跑时覆盖清理）。
- **`Movie Context` 输入解析**：
  - `--context <file>` 按扩展名自动识别两种格式：`.json` 文件严格校验为包含可选 `title`、`synopsis`、`glossary`（`{ source, target }` 列表）的结构化契约（与共享包模型保持同构）；`.txt` 或 `.md` 纯文本文件直接读取内容作为 `synopsis` 背景信息传入。
  - `--title <name>` 可单独使用，也可在同时传入 `--context` 时覆盖其中的片名字段。
  - `retranslate` 未传入 `--context` 或 `--title` 时，沿用状态 JSON 中已有 `Movie Context` 执行全量重译；传入新值时先更新并写回状态 JSON 再清空旧译文重译。
- **Fail-fast 输出校验与 `Ctrl+C` 中断语义**：
  - 默认输出路径为电影同目录 `<电影原名>.zh.srt`，支持 `-o/--output` 指定其他目标路径。
  - `run`、`resume`、`retranslate` 在启动音轨提取或任何 LLM 翻译请求之前，均先执行前置校验：若目标 `.srt` 已存在且未传 `--force`，立刻报错退出，避免浪费识别耗时与翻译 Token。
  - `resume` 检测到全部 `Subtitle Segment` 均已有非空译文时，直接跳过翻译请求并完成纯中文 `.srt` 导出。
  - CLI 捕获 `SIGINT`（`Ctrl+C`）并触发任务取消令牌，及时中止正在执行的 `ffmpeg`/外部子进程或在识别/翻译批次边界安全退出；已完成并写入状态 JSON 的译文批次予以保留，进程返回标准中断退出码 `130`。
- **音轨提取与三模式 ASR 流水线**：
  - 音轨提取依据选定的 `Audio Track` 原始流索引调用 `ffmpeg` 抽取 16kHz 单声道音频，支持取消令牌中断子进程。
  - `cloud` 模式统一采用 OpenAI 兼容 Whisper 协议（默认对接 Groq `whisper-large-v3`，固定识别语言为 `it`），将任务端配置项与根目录示例配置中的云端 ASR 变量对齐为 `ASR_CLOUD_BASE_URL`、`ASR_CLOUD_API_KEY`、`ASR_CLOUD_MODEL` 并移除未使用的旧云端密钥字段；对超过单次上传体积上限（如 20MB，留出 25MB 限制安全余量）的长音频按静音检测或兜底固定时长切分为单声道压缩切片，逐段识别并按各切片起始偏移精确还原全局时间戳。
  - 人声分离仅在 `ASR_PROVIDER=local` 且开启人声分离时执行；在 `mock` 或 `cloud` 模式下默认自动跳过人声分离并在终端提示，避免 macOS 开发机因未安装 `demucs` 而阻塞。
  - `local` 模式在 `local-gpu` 条件依赖组补充 `demucs` 与 `whisperx`（均附带 Windows 平台条件标记）并在执行函数内延迟导入；开启人声分离时先通过 `Demucs` 分离人声，再调用 `WhisperX`（`faster-whisper large-v3` + Silero VAD + 意大利语 Wav2Vec2 词级强制对齐）输出词级高精度时间戳；配置沿用 `ASR_MODEL`、`ASR_DEVICE` 并按需补充 `ASR_COMPUTE_TYPE`（默认 `float16`），模型下载与缓存路径直接尊重 `HF_HOME` / `HF_ENDPOINT` / `TORCH_HOME` 等标准环境变量。
  - 所有 ASR 引擎产出的结果在落盘 `Transcript` 前统一经长句切分处理，依据词级或句级时间戳按标点与停顿将超长片段（如超过 7 秒或字数超阈值）拆分为适合单屏观影的 `Subtitle Segment`。
- **上下文感知分批翻译与纯中文 `.srt` 导出**：
  - 沿用既有业务规则：按 30–50 条 `Subtitle Segment` 分批调用兼容 OpenAI 协议的云端 LLM，每批携带前 5 条已译对照作为滑动上下文与当前 `Movie Context`。
  - 强制要求模型返回与输入 `seq` 严格一一对应的结构化 JSON，校验序号完整性与非空性；单批失败自动重试最多 3 次，每批成功后立即经 Sink 写入状态 JSON，批次边界响应取消信号。
  - 中文译文按单行不超过 22 个汉字、最多 2 行自然断行；最终在任务端生成并写出标准 UTF-8 纯中文 `.srt` 文件（严格不包含意大利语原文）。

## Testing Decisions

- **好测试的标准**：所有自动化测试只验证对外可观测的行为契约（CLI 退出码、终端关键提示、本地状态 JSON 持久化内容、临时音频清理与失败保留副作用、最终导出的纯中文 `.srt` 文本内容与覆盖保护、以及既有 FastAPI HTTP 状态码与响应体），不耦合私有辅助函数或内部中间结构。
- **接缝一（CLI 顶层集成测试接缝）**：使用 `typer.testing.CliRunner` 直接调用 `subflow` CLI 入口（覆盖 `probe`、`run`、`resume`、`retranslate`、`list`），使用测试隔离的临时工作目录与真实文件系统读写状态 JSON、临时音频与 `.srt` 文件；仅在最外边界注入替身，包括 `ffprobe`/`ffmpeg` 命令执行器、ASR Provider（优先复用 `mock` 模式或轻量替身）与 LLM 翻译客户端。覆盖：音轨探测与意大利语推荐高亮、端到端 `run` 与 `.srt` 输出、目标 `.srt` 已存在与重复 `run` 的 Fail-fast 保护及 `--force` 覆盖、`--context` 的 JSON 与纯文本解析、`cloud` 长音频切片时间戳偏移拼接与长句切分、分批滑动上下文翻译与单批最多 3 次重试、中断后保留已译批次并通过 `resume` 续翻、`resume` 全量已译直接补导、`retranslate` 更新/沿用上下文覆盖重译、非 `local` 模式自动跳过人声分离、`local` Provider 延迟导入与依赖隔离分支，以及 `Transcript` 落盘后临时音频清理与失败保留。
- **接缝二（既有 FastAPI 集成测试接缝）**：保留并持续运行任务端既有的 FastAPI `TestClient` 测试集，验证核心流水线抽象与 Sink 解耦后，原有健康检查、音轨探测、任务接收与取消接口零回归。
- **先例与跨平台边界**：任务端已建立 `pytest` 与 FastAPI 依赖覆写先例；新增 CLI 集成测试沿用相同测试框架与外边界替身风格。受限于 macOS Intel 开发机无 NVIDIA GPU 且不安装 `local-gpu` 依赖，macOS 侧自动化测试覆盖全部逻辑分支与延迟导入边界，`local` 模式下 `Demucs` + `WhisperX` 的真实 CUDA 12.8 推理精度与显存表现需在 Windows 11 + RTX 5070 Ti 机器上完成端到端实测。

## Out of Scope

- 交互式终端向导（上下键选择音轨、命令行逐项问答填写片名与词表）。
- 任务端直接读写 SQLite 数据库，或将 CLI 产出的本地状态 JSON 自动反向导入服务端数据库。
- 本阶段新增或改造服务端路由、SQLite Schema 与 Web 前端页面（留待核心 Worker 能力完成后回流全栈阶段收口）。
- 独立的 `export` 子命令或自建模型下载/版本管理器。
- 中意双语 `.srt`、`.ass` 特效字幕、多版本翻译历史保留，或批量多影片并发队列。
- 意大利语以外的源语言识别，或中文以外的目标语言翻译。

## Further Notes

- **与旧全栈 Ticket 的共存与回流**：既有全栈规划下尚未开始的 06–10 号 Ticket 已标记为 `needs-triage` 暂缓执行。待本特性全部完成后，任务端核心识别、翻译与 `.srt` 能力已验证就绪，后续回归全栈阶段只需将既有 06–10 瘦身聚焦于服务端 HTTP 回调对接、SQLite 落库、Web 双列预览与前端导出交互。
- **跨平台同步提醒**：在 Windows 11 + RTX 5070 Ti 运行机上首次运行 `local` 模式前，需执行 GPU 可选依赖同步命令并确认系统已安装 `ffmpeg` / `ffprobe` 且位于 `PATH` 中。
