# 05: 运行中 Task 手动取消与任务删除清理

**What to build:** 补齐单任务生命周期的异常控制与清理能力。用户可在网页中一键取消正在运行的 `Task`——服务端向任务端发送取消指令，任务端通过每任务独立取消信号安全中止当前音轨提取、识别或翻译流程并回调将状态置为 `cancelled`，同时释放服务端内存互斥锁以便立刻启动下一个 `Task`；用户也可删除任意非运行中（或历史中断残留）的 `Task`，级联删除 SQLite 中的全部 `Subtitle Segment` 并同步清理其本地临时目录与产物。

**Blocked by:** 03: 端到端贯通（Tracer Bullet）：创建 Task、单任务内存互斥、Mock ASR 落库与 SSE 实时进度

**Status:** done

- [x] 用户点击取消运行中的 `Task` 后，任务端中止正在执行的子进程或流水线步骤，服务端将状态更新为 `cancelled`、通过 SSE 推送变更并释放内存互斥锁
- [x] 取消完成后，用户可立即创建并启动新的 `Task`，不再触发 `409 Conflict`
- [x] 用户可删除已完成、失败、已取消或因历史强杀进程停留在中间态的旧 `Task`；删除时级联清空对应 `subtitle_segments` 记录并清理该 `Task` 的临时目录与本地字幕产物
- [x] 删除当前正在运行的 `Task` 时服务端明确拒绝（提示先取消），避免并发破坏执行中目录
- [x] 服务端与任务端接缝测试覆盖：运行中取消中止与锁释放、删除级联清理数据库与本地临时目录

## Comments

- 2026-12-17：完成运行中 `Task` 手动取消与任务删除清理闭环（任务端 `TaskCancellationRegistry` / `TaskCancellationToken` 独立取消信号与子进程终止、`POST /tasks/{task_id}/cancel`、服务端 `POST /api/tasks/:id/cancel` 与 `DELETE /api/tasks/:id`、迟到回调防覆写、单事务级联清空 `subtitle_segments` 与本地数据目录产物安全清理、`TaskDto.isActive` 区分活跃与历史中断残留任务、前端取消/删除二次确认弹窗及 OpenAPI 文档同步），全仓库 `lint`、`format:check`、`typecheck`、`build` 与双端测试（Server 17 条、Worker 18 条）全部通过。
