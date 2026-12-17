import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { app } from "#src/app"
import { env } from "#src/env"
import { workerClient } from "#src/services/worker-client"

import { resetTestDatabase } from "./helpers/test-db"

describe("GET /api/health", () => {
  beforeEach(async () => {
    await resetTestDatabase()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("returns connected db and connected worker when worker is reachable", async () => {
    vi.spyOn(workerClient, "checkHealth").mockResolvedValue({
      status: "ok",
      asrProvider: "mock",
      asrModel: "large-v3",
      ffmpegAvailable: true,
      cudaAvailable: false
    })

    const response = await app.request("/api/health")

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({
      code: 200,
      message: "ok",
      data: {
        db: "connected",
        workerUrl: env.workerUrl,
        worker: "connected"
      }
    })
  })

  it("returns disconnected worker when worker health check returns null", async () => {
    vi.spyOn(workerClient, "checkHealth").mockResolvedValue(null)

    const response = await app.request("/api/health")

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({
      code: 200,
      message: "ok",
      data: {
        db: "connected",
        workerUrl: env.workerUrl,
        worker: "disconnected"
      }
    })
  })
})
