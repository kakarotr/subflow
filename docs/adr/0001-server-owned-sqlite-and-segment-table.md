---
status: accepted
---

# SQLite 仅由 Server 读写并将字幕分句持久化至 `subtitle_segments` 表

SubFlow 采用 Node 服务端（`apps/server`）与 Python 任务端（`apps/worker`）分离架构，且需要持久化每部电影的原始意大利语 `Transcript` 和中文译文以支持断点续翻、免重跑 ASR 重译与网页端对照预览。我们决定由 `apps/server` 作为 `data/subflow.db` 的唯一读写方，并在 SQLite 中新增 `subtitle_segments` 表存放所有 `Subtitle Segment`（`apps/worker` 通过 HTTP 回调批量上报分句并由 `apps/server` 单事务落库），而不是让 Worker 直接写 SQLite 或将分句存成 `data/` 目录下的零散 JSON 文件。

## Considered Options

- **Worker 与 Server 共同读写 SQLite**：容易触发 SQLite 跨进程写锁冲突，且需要在 TypeScript（Drizzle）与 Python 两侧重复维护同一套表结构。
- **分句存为 `data/tasks/<id>/*.json` 文件**：简单但破坏数据单一真相源，网页端按需查询、单批续翻更新及未来 V2 单句在线编辑都需要整文件读写与额外同步逻辑。

## Consequences

- `apps/server` 独占数据库 Schema 与写入权限，数据一致性最高，且天然支持断点续翻（仅补翻 `translated_text IS NULL` 的分句）和后续单句编辑。
- `apps/worker` 完成 ASR 识别及每批翻译后需通过 HTTP 回调将分句发送给 `apps/server`；一部电影约 1200~2000 条分句（约 200KB JSON），本地回环传输与单事务写入开销极低。
