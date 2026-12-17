# 01: 前置整理：对齐 Task 术语、初始化共享契约包与双端测试接缝

**What to build:** 为后续所有纵向切片打好统一术语、共享类型与自动化测试基础。将任务端现有的旧称 `job` 接口与模型统一改名为规范术语 `Task`；初始化前后端共享类型包（提供 `Task` 状态枚举、`Task` DTO、`Audio Track`、`Subtitle Segment`、`Movie Context` 与 SSE 事件契约）；建立服务端进程内 HTTP/SSE 测试接缝（配合测试隔离 SQLite）与任务端 FastAPI 测试接缝，并跑通双端首个健康检查测试。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] 任务端所有任务相关路由、请求与回调模型均统一使用 `Task` 命名，不再残留 `job` 命名，且前后端健康检查联调保持正常
- [x] 共享类型包可被前端与服务端正常引用并参与工作区类型检查与构建，导出完整的 `Task`、`Audio Track`、`Subtitle Segment`、`Movie Context` 与 SSE 事件类型契约
- [x] 服务端具备基于 Hono 进程内请求入口与测试隔离 SQLite 的集成测试能力，且健康检查集成测试通过
- [x] 任务端具备基于 FastAPI 测试客户端的集成测试能力，且健康检查与 `Task` 接收冒烟测试通过
- [x] 工作区 lint、format check、typecheck 与双端测试全部通过
