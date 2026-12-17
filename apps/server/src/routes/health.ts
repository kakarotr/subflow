import type { HealthStatus } from "@subflow/shared"

import { sql } from "drizzle-orm"
import { Hono } from "hono"

import { db } from "#src/database"
import { env } from "#src/env"
import { ok } from "#src/libs/response"
import { workerClient } from "#src/services/worker-client"

export const healthRoute = new Hono()

healthRoute.get("/", async (ctx) => {
  // 探测 Worker 进程前先验证 SQLite 连通性
  await db.run(sql`select 1`)
  const workerHealth = await workerClient.checkHealth()

  const payload: HealthStatus = {
    db: "connected",
    workerUrl: env.workerUrl,
    worker: workerHealth ? "connected" : "disconnected"
  }

  return ok(ctx, payload)
})
