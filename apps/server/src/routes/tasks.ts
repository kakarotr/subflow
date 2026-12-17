import { createTaskSchema } from "@subflow/shared"
import { Hono } from "hono"
import { streamSSE } from "hono/streaming"

import { ok } from "#src/libs/response"
import { zValidator } from "#src/libs/validator"
import { taskRuntime } from "#src/services/task-runtime"
import { taskService } from "#src/services/task-service"

export const tasksRoute = new Hono()

tasksRoute
  .get("/", async (ctx) => {
    const items = await taskService.listTasks()
    return ok(ctx, items)
  })
  .post("/", zValidator("json", createTaskSchema), async (ctx) => {
    const body = ctx.req.valid("json")
    const task = await taskService.createAndStartTask(body)
    return ok(ctx, task, "ok", 201)
  })
  .get("/events", (ctx) => {
    return streamSSE(ctx, async (stream) => {
      // 串行化 SSE 写入并吞掉断开后的写入异常，避免并发乱序或未捕获拒绝
      let writeQueue = Promise.resolve()
      const enqueueWrite = (writeFn: () => Promise<unknown>) => {
        writeQueue = writeQueue
          .then(async () => {
            await writeFn()
          })
          .catch(() => undefined)
      }

      const unsubscribe = taskRuntime.subscribe((event) => {
        enqueueWrite(() =>
          stream.writeSSE({
            event: event.type,
            data: JSON.stringify(event)
          })
        )
      })

      const heartbeat = setInterval(() => {
        enqueueWrite(() => stream.write(": heartbeat\n\n"))
      }, 25_000)

      // 挂起回调直到客户端断开，否则 streamSSE 会在回调 return 后自动 close()
      await new Promise<void>((resolve) => {
        const cleanup = () => {
          clearInterval(heartbeat)
          unsubscribe()
          ctx.req.raw.signal.removeEventListener("abort", cleanup)
          resolve()
        }

        stream.onAbort(cleanup)
        // 兼容直接通过 AbortSignal 中止请求的场景（如测试或代理主动中断）
        ctx.req.raw.signal.addEventListener("abort", cleanup, { once: true })
      })
    })
  })
  .post("/:id/cancel", async (ctx) => {
    const taskId = ctx.req.param("id")
    const task = await taskService.cancelTask(taskId)
    return ok(ctx, task)
  })
  .delete("/:id", async (ctx) => {
    const taskId = ctx.req.param("id")
    const result = await taskService.deleteTask(taskId)
    return ok(ctx, result)
  })
