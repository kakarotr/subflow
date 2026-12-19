# 01: CLI 基础骨架、流水线 Sink 解耦、probe/list 与 mock 端到端闭环（Tracer Bullet）

**What to build:** 搭建独立可运行的非交互式 `subflow` CLI 入口并完成核心流水线与传输层解耦，打通第一条从命令行到 `Transcript` 本地落盘的完整纵向闭环。在任务端引入 `typer` 与 `rich`，将任务端调整为本地可安装 Python 包并注册 `subflow` 命令（同时在仓库根目录提供便捷调用入口）；在既有回调协议上演进通用进度、转录与译文 Sink 契约，使核心流水线模块独立于 FastAPI（保持现有 HTTP 接口与测试零回归）；实现数据目录下的本地 JSON 状态存储与按「电影名标识 + 绝对路径短哈希」目录定位机制（零 SQLite 直连）；打通 `subflow probe <video>`（表格展示 `Audio Track` 并高亮推荐意大利语轨）、`subflow list`（展示本地已保存任务状态）以及 `subflow run <video> --provider mock`（支持 `--track`、`--provider`、`--vocal-separation`/`--no-vocal-separation`、`-o/--output`、`--force`、前置覆盖与重复 `run` Fail-fast 保护、以及 `Ctrl+C` 中止返回退出码 `130`），并建立 `CliRunner` 顶层集成测试接缝。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] 任务端引入 `typer` 与 `rich` 并注册可执行的 `subflow` CLI 入口，仓库根目录提供统一便捷启动命令，工作区依赖同步在 macOS 正常通过
- [x] 核心流水线通过可插拔的进度/转录/译文 Sink 抽象与 FastAPI 解耦，现有 FastAPI 路由（健康检查、音轨探测、任务创建与取消）及全部既有 pytest 测试保持绿灯
- [x] `subflow probe <video>` 能以清晰表格输出所有 `Audio Track` 元数据并高亮系统推荐的意大利语轨道；面对不存在文件或探测失败返回明确非零退出码与错误提示
- [x] `subflow run <video> --provider mock` 能实时展示阶段进度并将 `Transcript` 与任务元数据落盘到本地状态 JSON（不触碰 SQLite）；目标 `.srt` 已存在或同一影片已存在本地 `Transcript` 且未传 `--force` 时在启动执行前即快速报错退出，传入 `--force` 时允许覆盖执行
- [x] 运行中触发 `SIGINT`（`Ctrl+C`）能通过取消令牌安全中止任务并以退出码 `130` 退出；`subflow list` 能列出所有本地已保存任务的状态摘要与状态文件路径
- [x] 建立基于 `typer.testing.CliRunner` 的顶层集成测试接缝，覆盖 `probe`、`run`（`mock`）、`list`、Fail-fast 保护、`--force` 覆盖与取消退出码，且 `ruff` 检查与格式化检查全部通过

## Comments

- 2026-12-19：完成 Ticket #1（CLI 基础骨架、流水线 Sink 解耦、`probe`/`list` 与 `run --provider mock` 端到端闭环）。任务端引入 `typer` 与 `rich` 并通过 `hatchling` 注册 `subflow` 入口（根目录 `pnpm subflow` / 任务端 `pnpm --filter @subflow/worker cli`）；新增 `PipelineSink` 抽象解耦 `run_subtitle_pipeline` 与 FastAPI（`ServerCallbackClient` 实现该协议，原有 HTTP 路由与测试零回归）；实现 `data/cli-tasks/<slug>-<hash8>/state.json` 本地原子状态持久化（零 SQLite 直连）、`CliPipelineSink` 终端进度渲染与 `sigint_cancellation`（优雅中止并返回退出码 `130`）；打通 `subflow probe`、`subflow list` 与 `subflow run --provider mock`（含 `--track`/`--provider`/`--vocal-separation`/`--no-vocal-separation`/`-o`/`--force` 及目标 `.srt` / 已有 `Transcript` 的 Fail-fast 保护）。验证结果：`uv run --directory apps/worker pytest` 36 项全部通过（含 18 项新增 CLI/Sink 测试与 18 项既有 FastAPI 测试），`ruff check .`、`ruff format --check .` 与 `uv run --project apps/worker subflow --help` 均通过（`PipelineSink` 译文批量落盘方法留待 Ticket #3 按最小实现演进）。
