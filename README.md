# SubFlow

纯本地运行的个人电影字幕生成工具：识别意大利语电影语音并生成中文字幕（现阶段源语言固定为意大利语，目标语言恒定为中文）。

## 技术栈与目录结构

仓库采用 `pnpm workspace` + `Turborepo` 管理的混合语言 Monorepo：

```text
subflow/
├── apps/
│   ├── web/        # @subflow/web — React 19 + TypeScript + Vite + Tailwind CSS v4 + HeroUI v3
│   ├── server/     # @subflow/server — Node.js + TypeScript + Hono + Drizzle ORM + SQLite (libsql)
│   └── worker/     # @subflow/worker — Python 3.12 + uv + FastAPI + FFmpeg/ASR/字幕流水线
├── packages/
│   └── shared/     # @subflow/shared — 前后端共享 TypeScript 类型与 Zod 校验契约
├── docs/           # 架构决策记录 (ADR)、OpenAPI 文档 (api.json) 与交互原型
└── data/           # 本地运行时数据（SQLite、临时音轨、输出字幕，已 git 忽略）
```

### 核心职责边界

- **`apps/web`**：本地 Web 界面，负责媒体浏览、音轨选择与任务状态展示（开发态通过 Vite 代理 `/api` 至服务端）。
- **`apps/server`**：唯一负责读写 SQLite（`data/subflow.db`）的模块，通过 HTTP 编排 Worker 并通过 SSE 向前端推送任务进度。
- **`apps/worker`**：负责音视频探测与音轨提取、ASR 语音识别及字幕处理，通过 HTTP 回调将状态与分句结果上报给服务端。

## 环境要求

- **Node.js** + **pnpm**（`pnpm@11.7.0`）
- **Python** `>=3.11,<3.13`（推荐 `3.12`）与 **uv**
- **FFmpeg / FFprobe**（用于媒体音轨探测与音频提取）
- **可选（Windows 11 本地 GPU 推理）**：NVIDIA RTX 5070 Ti（CUDA 12.8）

## 快速开始

1. **配置环境变量**

   ```bash
   cp .env.example .env
   ```

   按需填写 `.env`（常用配置见下方说明）。

2. **安装依赖**

   ```bash
   # macOS / 通用环境
   pnpm bootstrap

   # Windows 11 + RTX 5070 Ti 如需本地 GPU 推理，额外执行：
   pnpm --filter @subflow/worker sync:gpu
   ```

3. **初始化本地数据库**

   ```bash
   pnpm --filter @subflow/server db:push
   ```

4. **启动开发环境**

   ```bash
   # 同时启动 web、server 与 worker
   pnpm dev
   ```

   默认端口可在 `.env` 中配置：
   - Web：`http://localhost:5173`（`WEB_PORT=5173`）
   - Server：`http://127.0.0.1:3001`（`SERVER_PORT=3001`）
   - Worker：`http://127.0.0.1:8001`（`WORKER_PORT=8001`）

## 常用命令

### 启动单端

```bash
pnpm dev:app     # 仅启动 web + server（含 shared）
pnpm dev:web     # 仅启动前端
pnpm dev:server  # 仅启动服务端
pnpm dev:worker  # 仅启动 Python Worker
pnpm subflow     # 运行 Worker CLI（uv run --project apps/worker subflow）
```

### 检查、测试与构建

```bash
pnpm lint          # 全仓库代码检查
pnpm format:check  # 格式检查（自动格式化：pnpm format）
pnpm typecheck     # TypeScript 类型检查
pnpm test          # 运行测试
pnpm build         # 构建产物

# Worker 单端检查与测试
uv run --directory apps/worker ruff check .
uv run --directory apps/worker ruff format --check .
uv run --directory apps/worker pytest
```

## 环境变量说明

完整模板见 [`.env.example`](./.env.example)：

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `WEB_PORT` / `SERVER_PORT` / `WORKER_PORT` | 三端监听端口 | `5173` / `3001` / `8001` |
| `WORKER_URL` | 服务端访问 Worker 的地址 | `http://127.0.0.1:8001` |
| `DATA_DIR` | SQLite、临时音轨与字幕产物目录 | `./data` |
| `MEDIA_ROOT_DIR` | 默认浏览的视频根目录（留空则不预设） | 空 |
| `ASR_PROVIDER` | ASR 引擎模式（`mock` / `cloud` / `local`） | `cloud` |
| `ASR_MODEL` / `ASR_DEVICE` | 本地 ASR 模型与设备 | `large-v3` / `cuda` |
| `ENABLE_VOCAL_SEPARATION` | 是否启用人声分离 | `true` |
| `ASR_CLOUD_BASE_URL` / `ASR_CLOUD_API_KEY` / `ASR_CLOUD_MODEL` | 云端 ASR 配置（OpenAI 兼容 Whisper 协议，`ASR_PROVIDER=cloud` 时使用） | `https://api.groq.com/openai/v1` / 空 / `whisper-large-v3` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 字幕翻译 LLM 配置 | 空 |

## 相关文档

- 开发规范与协作约束：[`AGENTS.md`](./AGENTS.md)
- 领域术语表：[`GLOSSARY.md`](./GLOSSARY.md)
- 架构决策记录：
  - [`0001-server-owned-sqlite-and-segment-table.md`](./docs/adr/0001-server-owned-sqlite-and-segment-table.md)
  - [`0002-dual-platform-asr-provider-isolation.md`](./docs/adr/0002-dual-platform-asr-provider-isolation.md)
- 接口文档（OpenAPI）：[`docs/api.json`](./docs/api.json)
- MVP 交互原型：[`docs/prototypes/subflow-mvp-prototype.html`](./docs/prototypes/subflow-mvp-prototype.html)
