# 03: 端到端贯通（Tracer Bullet）：创建 Task、单任务内存互斥、Mock ASR 落库与 SSE 实时进度

**What to build:** 打通第一条纵贯前端、服务端、SQLite 与任务端的完整垂直闭环。用户可在网页提交本地影片路径创建并启动 `Task`；服务端扩展 `tasks` 表并新增 `subtitle_segments` 表（遵循 `ADR-0001`），在进程内存中维护单任务互斥锁（运行中再次提交返回 `409 Conflict`）；任务端以 `mock` 模式执行流水线并通过 HTTP 回调实时上报阶段进度与 `Transcript` 分句单事务落库；前端通过 SSE 实时展示状态与进度推进，刷新页面后自动恢复完整任务列表快照。

**Blocked by:** 01: 前置整理：对齐 Task 术语、初始化共享契约包与双端测试接缝, 02: 前端交互原型：产出 SubFlow MVP 全流程可交互 HTML 原型图

**Status:** done

- [x] SQLite 包含扩展后的 `tasks` 表与新增的 `subtitle_segments` 表（含 `(task_id, seq)` 唯一约束），且所有写操作均仅由服务端完成
- [x] 用户可通过网页表单提交本地路径创建并启动 `Task`，列表项通过 SSE 实时展示阶段变化与进度百分比，刷新页面后能完整恢复任务状态
- [x] 当已有一个 `Task` 处于运行中时，再次发起创建或启动请求返回 `409 Conflict` 并给出明确前端提示，且不会触发任务端并发执行；任务终态回调到达后自动释放内存互斥锁
- [x] 任务端在 `mock` 模式下完成识别后通过 HTTP 回调将 `Transcript` 分句单事务写入 `subtitle_segments` 表，并将 `Task` 推进至完成态
- [x] 服务端与任务端高层次接缝测试覆盖：创建 `Task`、409 互斥保护与锁释放、回调单事务落库 `Transcript`、SSE 进度事件推送

## Comments

- 2026-12-16：完成端到端 Tracer Bullet 闭环（SQLite `tasks` 扩展与 `subtitle_segments` 建表、服务端单任务内存互斥与 SSE/内部回调接口、任务端 mock 流水线回调、前端表单提交/列表快照恢复/SSE 实时进度与 409 冲突提示），全仓库 `lint`、`format:check`、`typecheck`、`build` 与双端测试（Server 14 条、Worker 15 条）全部通过。
