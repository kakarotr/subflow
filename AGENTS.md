# 项目概述

SubFlow 是一个纯本地运行的个人电影字幕生成工具：识别意大利语电影语音并生成中文字幕（现阶段仅做意大利语识别，目标语言恒定为中文）。仓库采用 pnpm workspace + Turborepo 管理的混合语言 Monorepo，涵盖前端（React 19 + TypeScript + Vite + Tailwind CSS v4 + HeroUI v3）、服务端（Node.js + TypeScript + Hono + SQLite/libsql + Drizzle ORM）与任务端（Python 3.12 + `uv` + FastAPI）。

- 顶层目录与职责：
  - `apps/web`（`@subflow/web`）：前端单页应用，源码位于 `src/`（按 `components/`、`features/`、`libs/`、`services/` 拆分），开发态代理 `/api` 至服务端。
  - `apps/server`（`@subflow/server`）：Node 服务端，源码位于 `src/`（`app.ts`、`routes/`、`services/`、`database/`、`libs/`），唯一负责读写 SQLite（`data/subflow.db`）并编排任务端。
  - `apps/worker`（`@subflow/worker`）：Python 任务端，源码位于 `app/`（`api/`、`asr/`、`cli/`、`pipeline/`、`schemas.py`、`config.py`），通过薄 `package.json` 桥接至 pnpm/Turborepo，负责音视频处理、语音识别、字幕翻译流水线与独立 `subflow` CLI。
  - `packages/shared`（`@subflow/shared`）：前后端共享 TypeScript 类型与 Zod 校验契约（`zod` 版本通过 `pnpm-workspace.yaml` 的 `catalog` 统一锁定，并由该包对外复用）。
  - `data/`：本地运行时数据目录（SQLite 数据库、临时音轨与字幕产物，已 git 忽略，勿提交）。

# 开发前阅读

涉及以下场景时，先按需阅读对应文档：

- **业务术语与领域建模（命名数据模型、接口、目录或讨论业务概念）**：先读 `GLOSSARY.md`。
- **修改 SQLite 读写边界、字幕分句表结构或 Worker 回调落库逻辑**：先读 `docs/adr/0001-server-owned-sqlite-and-segment-table.md`。
- **调整 Worker Python 依赖、ASR 引擎实现或 macOS/Windows 跨平台逻辑**：先读 `docs/adr/0002-dual-platform-asr-provider-isolation.md`。
- **开发或调整前端页面布局、交互流程与状态展示（`apps/web`）**：先读 `docs/prototypes/subflow-mvp-prototype.html`（已确认的 MVP 三视图交互原型蓝图）。

文档维护约定：

- **文档增删改名时同步索引**：在 `docs/` 下新增、重命名或删除项目文档（`docs/agents/` 与 `docs/api.json` 除外）时，同步更新 `AGENTS.md` 的 `# 开发前阅读` 索引（写明触发场景与文件路径）。
- **文档有误或与现状不一致时**：先指出具体错误或差异，结合当前任务与已有实现判断，必要时与用户确认，并提醒同步修正对应文档。
- **文档缺失时主动提醒**：当出现后续会反复涉及的新模块、新流程或隐性约定，且现有 `docs/` 无法自然承接时，向用户建议新增文档（说明建议文件名、承载内容和触发阅读场景）。

# 协作与编码约束

- **默认只给建议**：只在会话中展示代码或修改建议，由用户自行编写；仅在用户明确要求修改文件时才直接编辑，除 `AGENTS.md` 明确要求同步更新的文档与索引外，只改动要求范围内的内容，不擅自扩大范围。
- **先暴露假设**：需求存在歧义或多种合理方案时，先说明假设与权衡并与用户确认，不默默选定后直接实现。
- **最小实现**：只编写解决当前问题所需的最小代码，不为一次性逻辑预留未请求的抽象、配置项或兜底分支。
- **代码注释**：所有代码注释与文档字符串统一使用中文。实现函数时，用一句简短的中文文档字符串说明函数用途；编写或修改函数体时，在关键步骤前用简短的中文注释说明这段代码在做什么，避免逐行复述。
- **接口文档**：默认采用 OpenAPI 协议并维护在 `docs/api.json`（便于导入 Postman 或共享文档平台）；仅按本次改动增量新增或更新涉及的接口（未授权改文件时则一并给出更新建议），不全量补录历史接口，保持与实际行为一致。
- **同步更新文档与结构**：涉及业务规则、数据结构或数据库表结构变更时，同步更新（未授权改文件时则一并给出更新建议）对应的需求、设计文档或 Schema 定义；若影响已有数据库，同时提供增量迁移方案。

# 安全与变更边界

- **控制依赖变更**：优先复用项目已有依赖；确需新增或升级依赖时，先说明理由并经用户确认。
- **高风险操作前确认**：涉及删除数据或目录、修改共享环境、Git 改写历史或强推等不可逆操作前，必须先向用户确认。
- **不执行任意代码**：不执行用户或模型提供的任意代码，也不引入执行不可信代码的逻辑。
- **不提交敏感信息**：不将密钥、凭证或真实业务数据写入或提交到仓库。

# 项目特有约束

- **前端原型优先**：设计或开发 `apps/web` 页面与交互时，除非用户明确要求直接编写实现代码，否则不直接输出或修改前端业务代码，而是先配合 `frontend-design` Skill 规划视觉层级、排版与信息架构，再调用 `generative_ui` Skill 生成独立可交互的 HTML 原型/交互图（覆盖页面布局、组件层级、关键状态流转与交互反馈，并贴合 HeroUI 视觉风格），供用户确认后自行照图实现。
- **业务不变量**：仅做本地单机个人工具；源语言现阶段固定为意大利语，目标语言恒定为中文；不引入 Redis/RabbitMQ 等重型中间件，SQLite 仅由 `apps/server` 读写，`apps/worker` 通过 HTTP 回调上报状态。
- **跨平台与 GPU 依赖隔离**：开发环境为 macOS Intel，正式运行环境为 Windows 11 + RTX 5070 Ti（Blackwell / CUDA 12.8）。`apps/worker` 的 GPU 依赖（`torch`、`torchaudio`、`faster-whisper` 等）必须置于 `pyproject.toml` 的 `local-gpu` 可选组并加 `sys_platform == 'win32'` 标记，且在业务代码中按需延迟导入；ASR 引擎统一通过 `ASRProvider` 抽象并由根目录 `.env` 的 `ASR_PROVIDER`（`mock` / `cloud` / `local`）切换。
- **服务端响应与前后端契约**：`apps/server` 路由统一通过 `apps/server/src/libs/response.ts` 的 `ok` / `fail` 返回 `{ code, message, data }`，`apps/web/src/libs/api.ts` 统一解包 `data`；`apps/worker` 的 Pydantic 模型采用 `CamelModel` 兼容前端/服务端的 `camelCase` 字段。
- **服务端模块组织与测试风格**：`apps/server` 不为路由或应用包裹 `createApp` / `createXxxRoute` 工厂函数，路由、`app` 与 `db` 直接导出单例；Service 与外部 Client 采用 `class`（构造函数带默认依赖）并导出默认单例，纯数据映射或无状态工具函数直接 `export function`；测试通过 `vitest.config.ts` 将 `SUBFLOW_DB_URL` 指向 `:memory:` 并在用例前重置表数据，外部 I/O 通过 `vi.spyOn(singleton, "method")` 替身。`apps/worker` 直接导出 `app = FastAPI(...)`，测试通过 FastAPI 原生 `app.dependency_overrides` 覆写依赖并在结束后清理。
- **语言与格式规范**：
  - `apps/web` 与 `apps/server` 的 TypeScript 锁定 `^6.0.x`（兼容 `typescript-eslint@8`），均采用无分号、无尾随逗号；`apps/web` TS 字符串用单引号、HTML/JSX 属性用双引号，`apps/server` 全部字符串用双引号。
  - `apps/worker` 源码位于 `app/` 下并保留各包 `__init__.py`，使用 `ruff` 检查与格式化；根目录 `pyrightconfig.json` 与 `.vscode/settings.json` 维护了 `apps/worker` 导入根路径。

# 验证

- 根据修改范围运行相关测试与检查。
- 无法运行时，明确说明未验证的内容及原因。
- 常用命令（均在仓库根目录执行，JS/TS 侧使用 `pnpm`，Python 侧使用 `uv run`）：
  - 启动开发与 CLI：`pnpm dev`（同时启动三端）、`pnpm dev:app`（仅 web + server）、`pnpm dev:web` / `pnpm dev:server` / `pnpm dev:worker`、`pnpm subflow`（或 `uv run --project apps/worker subflow`）
  - 依赖同步：`pnpm bootstrap`（macOS / 通用环境）；Windows 5070 Ti 需额外运行 `pnpm --filter @subflow/worker sync:gpu`
  - 检查与构建：`pnpm lint`、`pnpm format:check`（自动格式化：`pnpm format`）、`pnpm typecheck`、`pnpm build`
  - 数据库 Schema 同步：`pnpm --filter @subflow/server db:push`
  - Worker 单端检查与测试：`uv run --directory apps/worker ruff check .`、`uv run --directory apps/worker ruff format --check .`、`uv run --directory apps/worker pytest`
  - 特殊环境限制：macOS Intel 开发机无 NVIDIA GPU 且不安装 `local-gpu` 依赖，无法在本地验证 `ASR_PROVIDER=local` 及 CUDA 推理路径，相关改动需在 Windows 11（RTX 5070 Ti）环境实测。

## Agent skills

### Issue tracker

Issues and specs are tracked as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Uses the five default canonical triage labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` and `docs/adr/` at the repo root). See `docs/agents/domain.md`.
