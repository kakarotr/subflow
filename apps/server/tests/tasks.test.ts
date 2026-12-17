import type { ApiResponse, AudioTrack, MovieContext, TaskDto, TaskSseEvent } from "@subflow/shared"

import fs from "node:fs/promises"
import os from "node:os"
import path from "node:path"

import { asc, eq } from "drizzle-orm"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { app } from "#src/app"
import { db } from "#src/database"
import { subtitleSegments, tasks } from "#src/database/schema"
import { env } from "#src/env"
import { taskRuntime } from "#src/services/task-runtime"
import { toSubtitleSegmentDto } from "#src/services/task-service"
import { workerClient } from "#src/services/worker-client"

import { resetTestDatabase } from "./helpers/test-db"

/**
 * 解析 SSE 文本流中的标准事件帧（忽略心跳注释行）
 */
function parseSseFrames(raw: string): Array<{ event: string; data: TaskSseEvent }> {
  return raw
    .split("\n\n")
    .map((block) => block.trim())
    .filter((block) => block.length > 0 && !block.startsWith(":"))
    .map((block) => {
      let event = ""
      let data = ""
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) {
          event = line.slice("event:".length).trim()
        } else if (line.startsWith("data:")) {
          data = line.slice("data:".length).trim()
        }
      }
      return { event, data: JSON.parse(data) as TaskSseEvent }
    })
}

describe("Task API, internal callbacks, and SSE events", () => {
  beforeEach(async () => {
    taskRuntime.reset()
    await resetTestDatabase()
  })

  afterEach(() => {
    taskRuntime.reset()
    vi.restoreAllMocks()
  })

  it("lists tasks from the isolated sqlite database with full TaskDto fields", async () => {
    const now = new Date("2026-12-11T08:00:00.000Z")
    const audioTrackMeta: AudioTrack = {
      index: 1,
      codec: "dts",
      language: "ita",
      title: "Italian Original",
      channels: 6,
      isDefault: true
    }
    const movieContext: MovieContext = {
      title: "绝美之城",
      synopsis: "罗马作家在六十五岁生日后审视自己的过往。",
      glossary: [{ source: "Jep Gambardella", target: "杰普·甘巴尔代拉" }]
    }

    await db.insert(tasks).values({
      id: "task-1",
      title: "La Grande Bellezza",
      sourcePath: "/movies/grande-bellezza.mkv",
      status: "pending",
      progress: 0,
      stageMessage: "等待处理",
      audioTrackIndex: 1,
      audioTrackMeta,
      movieContext,
      createdAt: now,
      updatedAt: now
    })

    const response = await app.request("/api/tasks")
    const body = (await response.json()) as ApiResponse<TaskDto[]>

    expect(response.status).toBe(200)
    expect(body.code).toBe(200)
    expect(body.message).toBe("ok")
    expect(body.data).toHaveLength(1)
    expect(body.data[0]).toEqual({
      id: "task-1",
      title: "La Grande Bellezza",
      sourcePath: "/movies/grande-bellezza.mkv",
      outputPath: null,
      status: "pending",
      isActive: false,
      progress: 0,
      stageMessage: "等待处理",
      audioTrackIndex: 1,
      audioTrackMeta,
      enableVocalSeparation: true,
      autoSaveSubtitle: false,
      movieContext,
      errorMessage: null,
      createdAt: "2026-12-11T08:00:00.000Z",
      updatedAt: "2026-12-11T08:00:00.000Z"
    })
  })

  it("creates and dispatches a task via POST /api/tasks and validates input", async () => {
    const startTaskSpy = vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)

    const invalidRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "   " })
    })
    expect(invalidRes.status).toBe(400)
    expect(startTaskSpy).not.toHaveBeenCalled()

    const response = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sourcePath: "D:\\Movies\\La.Grande.Bellezza.2013.mkv",
        audioTrackIndex: 1,
        autoSaveSubtitle: true
      })
    })
    const body = (await response.json()) as ApiResponse<TaskDto>

    expect(response.status).toBe(201)
    expect(body.code).toBe(201)
    expect(body.data).toMatchObject({
      title: "La.Grande.Bellezza.2013",
      sourcePath: "D:\\Movies\\La.Grande.Bellezza.2013.mkv",
      status: "pending",
      isActive: true,
      progress: 0,
      audioTrackIndex: 1,
      enableVocalSeparation: true,
      autoSaveSubtitle: true
    })
    expect(startTaskSpy).toHaveBeenCalledTimes(1)
    expect(startTaskSpy).toHaveBeenCalledWith({
      taskId: body.data.id,
      sourcePath: "D:\\Movies\\La.Grande.Bellezza.2013.mkv",
      audioTrackIndex: 1
    })

    const savedRows = await db.select().from(tasks).where(eq(tasks.id, body.data.id))
    expect(savedRows).toHaveLength(1)
  })

  it("marks task failed and releases mutex when worker dispatch fails", async () => {
    const startTaskSpy = vi
      .spyOn(workerClient, "startTask")
      .mockRejectedValueOnce(new Error("worker offline"))
      .mockResolvedValueOnce(undefined)

    const failRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/a.mkv" })
    })
    const failBody = (await failRes.json()) as ApiResponse<null>

    expect(failRes.status).toBe(502)
    expect(failBody.code).toBe(502)
    expect(failBody.message).toContain("worker offline")

    const persisted = await db.select().from(tasks)
    expect(persisted).toHaveLength(1)
    expect(persisted[0].status).toBe("failed")
    expect(persisted[0].errorMessage).toBe("worker offline")

    // 确认互斥锁已释放，后续新任务可以正常创建
    const retryRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/b.mkv" })
    })
    expect(retryRes.status).toBe(201)
    expect(startTaskSpy).toHaveBeenCalledTimes(2)
  })

  it("enforces 409 single-task mutex and releases lock upon terminal progress callback", async () => {
    const startTaskSpy = vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)

    const createFirst = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/first.mkv" })
    })
    const firstBody = (await createFirst.json()) as ApiResponse<TaskDto>
    const firstTaskId = firstBody.data.id
    expect(createFirst.status).toBe(201)

    // 运行中再次创建应返回 409 且不触发任务端
    const conflictRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/second.mkv" })
    })
    expect(conflictRes.status).toBe(409)
    expect(startTaskSpy).toHaveBeenCalledTimes(1)

    // 上报中间进度后锁仍应保持占用
    const progressRes = await app.request(`/api/internal/tasks/${firstTaskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "transcribing",
        progress: 50,
        stageMessage: "正在识别意大利语语音"
      })
    })
    const progressBody = (await progressRes.json()) as ApiResponse<TaskDto>
    expect(progressRes.status).toBe(200)
    expect(progressBody.data.status).toBe("transcribing")
    expect(progressBody.data.isActive).toBe(true)
    expect(progressBody.data.progress).toBe(50)
    expect(progressBody.data.stageMessage).toBe("正在识别意大利语语音")

    const stillLockedRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/second.mkv" })
    })
    expect(stillLockedRes.status).toBe(409)

    // 上报非法进度与不存在任务返回 400 / 404
    const badProgressRes = await app.request(`/api/internal/tasks/${firstTaskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "transcribing", progress: 50.5 })
    })
    expect(badProgressRes.status).toBe(400)

    const notFoundRes = await app.request("/api/internal/tasks/missing-id/progress", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "completed", progress: 100 })
    })
    expect(notFoundRes.status).toBe(404)

    // 上报终态回调后自动释放锁，允许创建新任务
    const completeRes = await app.request(`/api/internal/tasks/${firstTaskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "completed",
        progress: 100,
        outputPath: "/movies/first.zh.srt"
      })
    })
    const completeBody = (await completeRes.json()) as ApiResponse<TaskDto>
    expect(completeRes.status).toBe(200)
    expect(completeBody.data.status).toBe("completed")
    expect(completeBody.data.isActive).toBe(false)
    expect(completeBody.data.outputPath).toBe("/movies/first.zh.srt")

    const createSecond = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/second.mkv" })
    })
    expect(createSecond.status).toBe(201)
    expect(startTaskSpy).toHaveBeenCalledTimes(2)
  })

  it("persists transcript segments atomically via PUT /api/internal/tasks/:id/transcript", async () => {
    const now = new Date("2026-12-11T08:00:00.000Z")
    await db.insert(tasks).values({
      id: "task-transcript",
      title: "Cinema Paradiso",
      sourcePath: "/movies/cinema-paradiso.mkv",
      createdAt: now,
      updatedAt: now
    })

    // 首次写入两句原始转录
    const firstPut = await app.request("/api/internal/tasks/task-transcript/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segments: [
          { seq: 1, startMs: 500, endMs: 3200, sourceText: "Buonasera a tutti." },
          { seq: 2, startMs: 3600, endMs: 6800, sourceText: "Benvenuti a Roma." }
        ]
      })
    })
    expect(firstPut.status).toBe(200)
    expect(await firstPut.json()).toEqual({
      code: 200,
      message: "ok",
      data: { count: 2 }
    })

    // 校验结束时间早于开始时间返回 400、任务不存在返回 404
    const invalidTimeRes = await app.request("/api/internal/tasks/task-transcript/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segments: [{ seq: 1, startMs: 4000, endMs: 2000, sourceText: "Invalid range" }]
      })
    })
    expect(invalidTimeRes.status).toBe(400)

    const missingTaskRes = await app.request("/api/internal/tasks/missing-id/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segments: [] })
    })
    expect(missingTaskRes.status).toBe(404)

    // 触发 (task_id, seq) 唯一约束冲突时应单事务回滚，保留原有两句分句不被清空
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    const rollbackRes = await app.request("/api/internal/tasks/task-transcript/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segments: [
          { seq: 1, startMs: 100, endMs: 1000, sourceText: "First" },
          { seq: 1, startMs: 1100, endMs: 2000, sourceText: "Duplicate seq" }
        ]
      })
    })
    expect(rollbackRes.status).toBe(500)

    const afterRollback = await db
      .select()
      .from(subtitleSegments)
      .where(eq(subtitleSegments.taskId, "task-transcript"))
      .orderBy(asc(subtitleSegments.seq))
    expect(afterRollback.map(toSubtitleSegmentDto)).toEqual([
      {
        seq: 1,
        startMs: 500,
        endMs: 3200,
        sourceText: "Buonasera a tutti.",
        translatedText: null
      },
      {
        seq: 2,
        startMs: 3600,
        endMs: 6800,
        sourceText: "Benvenuti a Roma.",
        translatedText: null
      }
    ])

    // 正常再次覆写应替换旧分句
    const overwriteRes = await app.request("/api/internal/tasks/task-transcript/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segments: [{ seq: 1, startMs: 1000, endMs: 2500, sourceText: "Ciao mondo." }]
      })
    })
    expect(overwriteRes.status).toBe(200)

    const overwritten = await db
      .select()
      .from(subtitleSegments)
      .where(eq(subtitleSegments.taskId, "task-transcript"))
    expect(overwritten.map(toSubtitleSegmentDto)).toEqual([
      {
        seq: 1,
        startMs: 1000,
        endMs: 2500,
        sourceText: "Ciao mondo.",
        translatedText: null
      }
    ])
  })

  it("streams task progress and terminal events over GET /api/tasks/events", async () => {
    vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)

    const abortController = new AbortController()
    const sseResponse = await app.request("/api/tasks/events", {
      signal: abortController.signal
    })

    expect(sseResponse.status).toBe(200)
    expect(sseResponse.headers.get("content-type")).toContain("text/event-stream")

    const reader = sseResponse.body!.getReader()
    const decoder = new TextDecoder()

    // 并行收集 SSE 帧，待收到 3 条事件后主动中止流
    const collectedPromise = (async () => {
      let buffer = ""
      while (parseSseFrames(buffer).length < 3) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
      }
      abortController.abort()
      return parseSseFrames(buffer)
    })()

    // 等待一个微任务确保 streamSSE 回调已完成订阅注册
    await Promise.resolve()

    const createRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/sse-demo.mkv" })
    })
    const created = (await createRes.json()) as ApiResponse<TaskDto>
    const taskId = created.data.id

    await app.request(`/api/internal/tasks/${taskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "transcribing",
        progress: 65,
        stageMessage: "Mock ASR 识别中"
      })
    })

    await app.request(`/api/internal/tasks/${taskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "completed",
        progress: 100,
        outputPath: "/movies/sse-demo.zh.srt"
      })
    })

    const frames = await collectedPromise
    expect(frames).toEqual([
      {
        event: "task.progress",
        data: {
          type: "task.progress",
          taskId,
          status: "pending",
          progress: 0,
          stageMessage: null
        }
      },
      {
        event: "task.progress",
        data: {
          type: "task.progress",
          taskId,
          status: "transcribing",
          progress: 65,
          stageMessage: "Mock ASR 识别中"
        }
      },
      {
        event: "task.completed",
        data: {
          type: "task.completed",
          taskId,
          outputPath: "/movies/sse-demo.zh.srt"
        }
      }
    ])
  })

  it("enforces (task_id, seq) uniqueness, cascades delete on subtitle_segments, and maps DTOs", async () => {
    const now = new Date("2026-12-11T08:00:00.000Z")
    await db.insert(tasks).values({
      id: "task-1",
      title: "La Grande Bellezza",
      sourcePath: "/movies/grande-bellezza.mkv",
      createdAt: now,
      updatedAt: now
    })

    await db.insert(subtitleSegments).values({
      taskId: "task-1",
      seq: 1,
      startMs: 500,
      endMs: 3200,
      sourceText: "Buonasera a tutti, benvenuti a Roma.",
      translatedText: null
    })

    await expect(
      db.insert(subtitleSegments).values({
        taskId: "task-1",
        seq: 1,
        startMs: 3300,
        endMs: 5000,
        sourceText: "Duplicate seq",
        translatedText: null
      })
    ).rejects.toThrow()

    const rows = await db
      .select()
      .from(subtitleSegments)
      .where(eq(subtitleSegments.taskId, "task-1"))
    expect(rows).toHaveLength(1)
    expect(toSubtitleSegmentDto(rows[0])).toEqual({
      seq: 1,
      startMs: 500,
      endMs: 3200,
      sourceText: "Buonasera a tutti, benvenuti a Roma.",
      translatedText: null
    })

    await db.delete(tasks).where(eq(tasks.id, "task-1"))
    const remaining = await db
      .select()
      .from(subtitleSegments)
      .where(eq(subtitleSegments.taskId, "task-1"))
    expect(remaining).toHaveLength(0)
  })

  it("cancels a running task, ignores late callbacks, releases mutex, and streams task.cancelled", async () => {
    const startTaskSpy = vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)
    const cancelTaskSpy = vi
      .spyOn(workerClient, "cancelTask")
      .mockImplementation(async (taskId) => ({ taskId, cancelled: true }))

    const abortController = new AbortController()
    const sseResponse = await app.request("/api/tasks/events", {
      signal: abortController.signal
    })
    const reader = sseResponse.body!.getReader()
    const decoder = new TextDecoder()

    const collectedPromise = (async () => {
      let buffer = ""
      while (parseSseFrames(buffer).length < 2) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
      }
      abortController.abort()
      return parseSseFrames(buffer)
    })()

    await Promise.resolve()

    const createRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/cancel-me.mkv" })
    })
    const created = (await createRes.json()) as ApiResponse<TaskDto>
    const taskId = created.data.id
    expect(createRes.status).toBe(201)

    // 取消运行中任务应转发指令至任务端（回调抵达前仍处于活跃态）
    const cancelRes = await app.request(`/api/tasks/${taskId}/cancel`, { method: "POST" })
    const cancelBody = (await cancelRes.json()) as ApiResponse<TaskDto>
    expect(cancelRes.status).toBe(200)
    expect(cancelBody.data.isActive).toBe(true)
    expect(cancelTaskSpy).toHaveBeenCalledWith(taskId)

    // 模拟任务端安全中止后回调 cancelled
    const cancelledCb = await app.request(`/api/internal/tasks/${taskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "cancelled",
        progress: 45,
        stageMessage: "用户手动取消任务"
      })
    })
    const cancelledBody = (await cancelledCb.json()) as ApiResponse<TaskDto>
    expect(cancelledCb.status).toBe(200)
    expect(cancelledBody.data.status).toBe("cancelled")
    expect(cancelledBody.data.isActive).toBe(false)
    expect(cancelledBody.data.stageMessage).toBe("用户手动取消任务")

    // 取消后迟到的完成/进度回调不应覆盖已取消状态
    const lateCb = await app.request(`/api/internal/tasks/${taskId}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status: "completed",
        progress: 100,
        outputPath: "/movies/cancel-me.zh.srt"
      })
    })
    const lateBody = (await lateCb.json()) as ApiResponse<TaskDto>
    expect(lateCb.status).toBe(200)
    expect(lateBody.data.status).toBe("cancelled")

    // 互斥锁已释放，立即发起新任务不再触发 409
    const nextRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/next.mkv" })
    })
    expect(nextRes.status).toBe(201)
    expect(startTaskSpy).toHaveBeenCalledTimes(2)

    const frames = await collectedPromise
    expect(frames).toEqual([
      {
        event: "task.progress",
        data: {
          type: "task.progress",
          taskId,
          status: "pending",
          progress: 0,
          stageMessage: null
        }
      },
      {
        event: "task.cancelled",
        data: {
          type: "task.cancelled",
          taskId
        }
      }
    ])
  })

  it("finalizes cancellation on server fallback when worker has no running instance and rejects invalid cancels", async () => {
    vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)
    vi.spyOn(workerClient, "cancelTask")
      .mockRejectedValueOnce(new Error("worker offline"))
      .mockImplementationOnce(async (taskId) => ({ taskId, cancelled: false }))

    // 不存在的任务返回 404
    const missingRes = await app.request("/api/tasks/missing-id/cancel", { method: "POST" })
    expect(missingRes.status).toBe(404)

    // 历史强杀残留的中间态任务未持有内存锁，不可取消（返回 409）
    const now = new Date("2026-12-11T08:00:00.000Z")
    await db.insert(tasks).values({
      id: "stale-task",
      title: "Stale Movie",
      sourcePath: "/movies/stale.mkv",
      status: "transcribing",
      progress: 40,
      createdAt: now,
      updatedAt: now
    })
    const staleCancelRes = await app.request("/api/tasks/stale-task/cancel", { method: "POST" })
    expect(staleCancelRes.status).toBe(409)

    // 创建活跃任务后，Worker 不可达返回 502 且锁保持
    const createRes = await app.request("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "/movies/fallback.mkv" })
    })
    const created = (await createRes.json()) as ApiResponse<TaskDto>
    const taskId = created.data.id

    // 列表接口应精确区分当前活跃任务与历史强杀残留的中间态旧任务
    const listRes = await app.request("/api/tasks")
    const listBody = (await listRes.json()) as ApiResponse<TaskDto[]>
    expect(listRes.status).toBe(200)
    expect(listBody.data.find((item) => item.id === taskId)?.isActive).toBe(true)
    expect(listBody.data.find((item) => item.id === "stale-task")?.isActive).toBe(false)

    const offlineCancelRes = await app.request(`/api/tasks/${taskId}/cancel`, { method: "POST" })
    expect(offlineCancelRes.status).toBe(502)
    expect(taskRuntime.getActiveTaskId()).toBe(taskId)

    // Worker 反馈已无运行实例时，服务端兜底置 cancelled 并释放锁
    const fallbackCancelRes = await app.request(`/api/tasks/${taskId}/cancel`, { method: "POST" })
    const fallbackBody = (await fallbackCancelRes.json()) as ApiResponse<TaskDto>
    expect(fallbackCancelRes.status).toBe(200)
    expect(fallbackBody.data.status).toBe("cancelled")
    expect(fallbackBody.data.isActive).toBe(false)
    expect(taskRuntime.getActiveTaskId()).toBeNull()
  })

  it("rejects deleting a running task with 409 and cascade-cleans DB records and local artifacts for non-running and stale tasks", async () => {
    vi.spyOn(workerClient, "startTask").mockResolvedValue(undefined)

    const originalDataDir = env.dataDir
    const tempWorkspace = await fs.mkdtemp(path.join(os.tmpdir(), "subflow-task-delete-"))
    const testDataDir = path.join(tempWorkspace, "data")
    const externalMovieDir = path.join(tempWorkspace, "movies")
    await fs.mkdir(testDataDir, { recursive: true })
    await fs.mkdir(externalMovieDir, { recursive: true })
    env.dataDir = testDataDir

    try {
      // 1. 不存在的任务删除返回 404
      const missingRes = await app.request("/api/tasks/missing-id", { method: "DELETE" })
      expect(missingRes.status).toBe(404)

      // 2. 运行中的任务禁止删除（409），且不破坏目录与记录
      const createRes = await app.request("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sourcePath: path.join(externalMovieDir, "active.mkv") })
      })
      const activeTask = ((await createRes.json()) as ApiResponse<TaskDto>).data
      const activeTempDir = path.join(testDataDir, "tasks", activeTask.id)
      await fs.mkdir(activeTempDir, { recursive: true })
      await fs.writeFile(path.join(activeTempDir, "audio.wav"), "pcm-data")

      const deleteRunningRes = await app.request(`/api/tasks/${activeTask.id}`, {
        method: "DELETE"
      })
      expect(deleteRunningRes.status).toBe(409)
      await expect(fs.stat(activeTempDir)).resolves.toBeDefined()

      // 3. 历史强杀遗留中间态任务（无内存锁）允许删除，级联清空分句并清理数据目录内产物，但不触碰电影目录文件
      const now = new Date("2026-12-11T08:00:00.000Z")
      const externalMovieFile = path.join(externalMovieDir, "old.mkv")
      const externalSubtitleFile = path.join(externalMovieDir, "old.zh.srt")
      await fs.writeFile(externalMovieFile, "video-bytes")
      await fs.writeFile(externalSubtitleFile, "1\n00:00:01,000 --> 00:00:02,000\n你好\n")

      const staleTaskId = "stale-interrupted-task"
      const staleTempDir = path.join(testDataDir, "tasks", staleTaskId)
      const localSubtitleArtifact = path.join(testDataDir, "subtitles", `${staleTaskId}.zh.srt`)
      await fs.mkdir(staleTempDir, { recursive: true })
      await fs.mkdir(path.dirname(localSubtitleArtifact), { recursive: true })
      await fs.writeFile(path.join(staleTempDir, "extract.wav"), "wav-bytes")
      await fs.writeFile(localSubtitleArtifact, "local-srt-bytes")

      await db.insert(tasks).values({
        id: staleTaskId,
        title: "Interrupted Movie",
        sourcePath: externalMovieFile,
        outputPath: localSubtitleArtifact,
        status: "transcribing",
        progress: 55,
        createdAt: now,
        updatedAt: now
      })
      await db.insert(subtitleSegments).values([
        {
          taskId: staleTaskId,
          seq: 1,
          startMs: 1000,
          endMs: 2500,
          sourceText: "Ciao Roma.",
          translatedText: "你好罗马。"
        }
      ])

      const deleteStaleRes = await app.request(`/api/tasks/${staleTaskId}`, { method: "DELETE" })
      expect(deleteStaleRes.status).toBe(200)
      expect(await deleteStaleRes.json()).toEqual({
        code: 200,
        message: "ok",
        data: { id: staleTaskId }
      })

      // 数据库任务与字幕分句均被清空
      expect(await db.select().from(tasks).where(eq(tasks.id, staleTaskId))).toHaveLength(0)
      expect(
        await db.select().from(subtitleSegments).where(eq(subtitleSegments.taskId, staleTaskId))
      ).toHaveLength(0)

      // 数据目录下的临时工作目录与本地字幕产物已清理
      await expect(fs.stat(staleTempDir)).rejects.toThrow()
      await expect(fs.stat(localSubtitleArtifact)).rejects.toThrow()

      // 外部电影文件与电影同目录字幕文件保持完好
      await expect(fs.stat(externalMovieFile)).resolves.toBeDefined()
      await expect(fs.stat(externalSubtitleFile)).resolves.toBeDefined()

      // 4. 已完成任务若 outputPath 指向外部电影目录，删除任务不应删掉电影同目录的 .zh.srt
      const completedTaskId = "completed-external-srt"
      await db.insert(tasks).values({
        id: completedTaskId,
        title: "Completed Movie",
        sourcePath: externalMovieFile,
        outputPath: externalSubtitleFile,
        status: "completed",
        progress: 100,
        createdAt: now,
        updatedAt: now
      })

      const deleteCompletedRes = await app.request(`/api/tasks/${completedTaskId}`, {
        method: "DELETE"
      })
      expect(deleteCompletedRes.status).toBe(200)
      await expect(fs.stat(externalSubtitleFile)).resolves.toBeDefined()
    } finally {
      env.dataDir = originalDataDir
      await fs.rm(tempWorkspace, { recursive: true, force: true })
    }
  })

  it("returns unified 404 envelope for unknown routes", async () => {
    const response = await app.request("/api/non-existent")

    expect(response.status).toBe(404)
    expect(await response.json()).toEqual({
      code: 404,
      message: "Not Found",
      data: null
    })
  })
})
