import { Hono } from "hono"
import { HTTPException } from "hono/http-exception"
import { logger } from "hono/logger"

import { fail } from "#src/libs/response"
import { healthRoute, internalTasksRoute, mediaRoute, tasksRoute } from "#src/routes/index"

export const app = new Hono()

// Vitest 测试环境下跳过请求日志，保持测试输出整洁
if (process.env.NODE_ENV !== "test") {
  app.use("*", logger())
}

// 将 API 路由挂载到 Hono 应用实例
app.route("/api/health", healthRoute)
app.route("/api/tasks", tasksRoute)
app.route("/api/internal/tasks", internalTasksRoute)
app.route("/api/media", mediaRoute)

app.notFound((ctx) => {
  return fail(ctx, "Not Found", 404)
})

app.onError((err, ctx) => {
  if (err instanceof HTTPException) {
    return fail(ctx, err.message, err.status)
  }

  console.error(err)
  return fail(ctx, "Internal Server Error", 500)
})
