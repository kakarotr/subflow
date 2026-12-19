# 03: Movie Context 解析、上下文感知分批意→中翻译、断行与纯中文 .srt 导出

**What to build:** 补齐 `subflow run` 的后半程，实现从意大利语 `Transcript` 到自然流畅、可直接在播放器加载的纯中文 `Subtitle`（`<电影原名>.zh.srt`）的端到端交付。在 `run` 命令中接入 `--context <file>`（按扩展名同时支持结构化 `.json` 契约 `{ title, synopsis, glossary }` 与纯文本 `.txt`/`.md` 作为 `synopsis`）以及 `--title <name>`（可单独使用或覆盖上下文中的片名）；实现上下文感知的分批 LLM 翻译器，按 30–50 条 `Subtitle Segment` 分批、每批携带前 5 条已译对照作为滑动上下文与 `Movie Context` 调用兼容 OpenAI 协议的云端 LLM，强制校验返回 JSON 的 `seq` 完整性与非空性，单批异常自动重试最多 3 次，每批成功后立即经 Sink 落盘到本地状态 JSON 并在批次边界响应 `Ctrl+C` 保留已译批次；对单条中文译文执行每行不超过 22 个汉字、最多 2 行的自然断行；翻译全部完成后生成并写出标准 UTF-8 纯中文 `.srt`（严格不包含意大利语原文），默认输出至电影同目录 `<电影原名>.zh.srt` 并支持 `-o/--output` 与前置 `--force` 覆盖校验。

**Blocked by:** 01: CLI 基础骨架、流水线 Sink 解耦、probe/list 与 mock 端到端闭环（Tracer Bullet）

**Status:** done

- [x] `subflow run` 支持 `--context <file>` 解析结构化 `.json`（校验 `title`/`synopsis`/`glossary` 契约）与纯文本 `.txt`/`.md`（作为 `synopsis`），并支持 `--title <name>` 独立传参或覆盖片名；不传上下文时可正常完成翻译
- [x] 翻译器按 30–50 条 `Subtitle Segment` 分批并附带前 5 条已译滑动上下文与 `Movie Context` 调用 OpenAI 兼容 LLM，严格校验返回结构化 JSON 的 `seq` 一一对应与非空性，单批网络或格式异常自动重试最多 3 次
- [x] 每批翻译成功后即时写回本地状态 JSON 并推进终端进度；在批次边界响应 `Ctrl+C` 中止或在某批 3 次重试耗尽失败时，完整保留此前已成功落盘的译文批次
- [x] 单条中文译文按每行 ≤ 22 个汉字、最多 2 行自然断行；最终导出的 `.srt` 为合法 UTF-8 字幕（标准序号与 `HH:MM:SS,mmm --> HH:MM:SS,mmm` 时间戳），严格仅包含中文译文、不含意大利语原文
- [x] 默认输出纯中文 `.srt` 至电影同目录 `<电影原名>.zh.srt`，支持 `-o/--output` 自定义路径，且在执行音轨提取/翻译前即完成目标文件已存在保护校验（未传 `--force` 快速失败）
- [x] `CliRunner` 顶层集成测试覆盖 JSON/纯文本上下文解析、分批滑动上下文构造、单批重试与失败保留已译批次、中文断行规则及纯中文 `.srt` 落盘内容校验，且既有 FastAPI 测试与 `ruff` 检查全部通过

## Comments

- 2026-12-20：按 TDD 垂直切片完成 Ticket #3。加强 `schemas.py` 中 `MovieGlossaryEntry`/`MovieContext` 的去空白与 `extra="forbid"` 校验并新增 `app/cli/context.py` 支持 `.json`/`.txt`/`.md` 上下文解析与 `--title` 覆盖；新增 `app/pipeline/subtitle.py` 实现中文每行 ≤22 字、最多 2 行自然断行（优先标点/空格、避免行首孤立标点、极端超 44 字均分不丢字）与 UTF-8 无 BOM 纯中文 `.srt` 原子导出；新增 `app/pipeline/translator.py` 实现兼容 OpenAI 协议的分批意→中翻译器（默认 40 条/批、前 5 条滑动上下文、严格 `seq`（排除 bool）/非空校验、单批最多重试 3 次与批次边界取消）；在 `pipeline/sink.py` 新增 `TranslationSink` 子协议、`cli/sink.py` 实现 `save_translations` 即时落盘，并在 `pipeline/runner.py` 中作为可选阶段接入（不传 `translator` 时保持 FastAPI 回调零回归）；在 `cli/main.py` 为 `run` 接入 `--context`、`--title`、`get_translator` 与前置 Fail-fast 校验顺序调整（本地 `Transcript` 保护优先于目标 `.srt` 覆盖保护）。验证结果：`uv run --directory apps/worker ruff check .`、`ruff format --check .`（40 files already formatted）与 `pytest`（84 passed）全部通过。
