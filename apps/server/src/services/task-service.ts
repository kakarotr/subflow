import fs from "node:fs/promises"
import path from "node:path"

import {
  type CreateTaskInput,
  type DeleteTaskResult,
  type SubtitleSegment,
  TASK_STATUSES,
  type TaskDto,
  type TaskStatus
} from "@subflow/shared"
import { desc, eq } from "drizzle-orm"
import { HTTPException } from "hono/http-exception"

import type { AppDatabase } from "#src/database"
import type { NewTask, SubtitleSegmentRow, Task } from "#src/database/schema"

import { db } from "#src/database"
import { subtitleSegments, tasks } from "#src/database/schema"
import { env } from "#src/env"

import { taskRuntime, type TaskRuntime } from "./task-runtime"
import { type WorkerCancelTaskResult, workerClient, type WorkerClient } from "./worker-client"

const TERMINAL_STATUSES: ReadonlySet<TaskStatus> = new Set(["completed", "failed", "cancelled"])

/**
 * 判断目标路径是否严格位于指定根目录内部
 */
function isStrictlyWithinDir(rootDir: string, targetPath: string): boolean {
  const relative = path.relative(rootDir, targetPath)
  return (
    relative.length > 0 &&
    relative !== ".." &&
    !relative.startsWith(`..${path.sep}`) &&
    !path.isAbsolute(relative)
  )
}

/**
 * 将数据库任务记录转换为共享 TaskDto 契约对象
 */
export function toTaskDto(row: Task, isActive = false): TaskDto {
  return {
    id: row.id,
    title: row.title,
    sourcePath: row.sourcePath,
    outputPath: row.outputPath,
    status: row.status,
    isActive,
    progress: row.progress,
    stageMessage: row.stageMessage,
    audioTrackIndex: row.audioTrackIndex,
    audioTrackMeta: row.audioTrackMeta,
    enableVocalSeparation: row.enableVocalSeparation,
    autoSaveSubtitle: row.autoSaveSubtitle,
    movieContext: row.movieContext,
    errorMessage: row.errorMessage,
    createdAt: row.createdAt.toISOString(),
    updatedAt: row.updatedAt.toISOString()
  }
}

/**
 * 将数据库字幕分句记录转换为共享 SubtitleSegment 契约对象
 */
export function toSubtitleSegmentDto(row: SubtitleSegmentRow): SubtitleSegment {
  return {
    seq: row.seq,
    startMs: row.startMs,
    endMs: row.endMs,
    sourceText: row.sourceText,
    translatedText: row.translatedText
  }
}

export interface TaskProgressCallbackInput {
  status: TaskStatus
  progress: number
  stageMessage?: string | null
  outputPath?: string | null
  errorMessage?: string | null
}

/**
 * 管理持久化在 SQLite 中的字幕任务服务
 */
export class TaskService {
  constructor(
    private readonly database: AppDatabase = db,
    private readonly runtime: TaskRuntime = taskRuntime,
    private readonly worker: WorkerClient = workerClient,
    private readonly dataDir?: string
  ) {}

  /**
   * 按创建时间倒序列出全部字幕任务
   */
  async listTasks(): Promise<TaskDto[]> {
    const rows = await this.database.select().from(tasks).orderBy(desc(tasks.createdAt))
    const activeTaskId = this.runtime.getActiveTaskId()
    return rows.map((row) => toTaskDto(row, row.id === activeTaskId))
  }

  /**
   * 校验互斥锁、创建字幕任务并触发任务端异步执行
   */
  async createAndStartTask(input: CreateTaskInput): Promise<TaskDto> {
    if (!input.sourcePath?.trim()) {
      throw new HTTPException(400, { message: "无效的文件路径" })
    }

    const title = input.title?.trim() || this.parseFileName(input.sourcePath)

    const taskId = crypto.randomUUID()
    if (!this.runtime.acquire(taskId)) {
      throw new HTTPException(409, { message: "提交失败，已有在运行的任务" })
    }

    // 写库失败时立即释放内存锁，避免后续请求被永久阻塞
    let task: Task
    try {
      const now = new Date()
      const [inserted] = await this.database
        .insert(tasks)
        .values({
          id: taskId,
          title,
          sourcePath: input.sourcePath,
          status: "pending",
          progress: 0,
          audioTrackIndex: input.audioTrackIndex ?? null,
          audioTrackMeta: input.audioTrackMeta ?? null,
          enableVocalSeparation: input.enableVocalSeparation ?? true,
          autoSaveSubtitle: input.autoSaveSubtitle ?? false,
          movieContext: input.movieContext ?? null,
          createdAt: now,
          updatedAt: now
        })
        .returning()
      task = inserted
    } catch (err) {
      this.runtime.release(taskId)
      throw err
    }

    // 通知任务端启动流水线；失败时落盘失败态、释放锁并返回 502
    try {
      await this.worker.startTask({
        taskId,
        sourcePath: input.sourcePath,
        audioTrackIndex: input.audioTrackIndex ?? null
      })
      this.runtime.publish({
        type: "task.progress",
        taskId,
        status: "pending",
        progress: 0,
        stageMessage: null
      })
      return this.toDto(task)
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      await this.database
        .update(tasks)
        .set({ status: "failed", errorMessage: message, updatedAt: new Date() })
        .where(eq(tasks.id, taskId))
      this.runtime.release(taskId)
      this.runtime.publish({
        type: "task.failed",
        taskId,
        errorMessage: message
      })

      throw new HTTPException(502, { message: `任务启动失败，${message}`, cause: err })
    }
  }

  /**
   * 处理任务端上报的阶段进度或终态回调，并同步推送 SSE 事件
   */
  async handleProgressCallback(
    taskId: string,
    payload: TaskProgressCallbackInput
  ): Promise<TaskDto> {
    if (!TASK_STATUSES.includes(payload.status)) {
      throw new HTTPException(400, { message: `无效的任务状态: ${String(payload.status)}` })
    }

    if (
      typeof payload.progress !== "number" ||
      !Number.isInteger(payload.progress) ||
      payload.progress < 0 ||
      payload.progress > 100
    ) {
      throw new HTTPException(400, { message: "任务进度必须为 0 到 100 之间的整数" })
    }

    const [existing] = await this.database.select().from(tasks).where(eq(tasks.id, taskId)).limit(1)

    if (!existing) {
      throw new HTTPException(404, { message: "任务不存在" })
    }

    // 已进入终态的任务忽略迟到的状态回调，避免覆盖取消或已完成结果
    if (TERMINAL_STATUSES.has(existing.status)) {
      this.runtime.release(taskId)
      return this.toDto(existing)
    }

    // 按需构造更新字段，避免未传的可选字段把库里已有值覆盖成 null
    const patch: Partial<NewTask> = {
      status: payload.status,
      progress: payload.progress,
      updatedAt: new Date()
    }
    if (payload.stageMessage !== undefined) patch.stageMessage = payload.stageMessage
    if (payload.outputPath !== undefined) patch.outputPath = payload.outputPath
    if (payload.errorMessage !== undefined) patch.errorMessage = payload.errorMessage

    // 单次更新并返回最新行
    const [updated] = await this.database
      .update(tasks)
      .set(patch)
      .where(eq(tasks.id, taskId))
      .returning()

    if (!updated) {
      throw new HTTPException(404, { message: "任务不存在" })
    }

    // 终态先释放内存锁再推送事件，避免前端收到终态立刻提交新任务时撞上 409
    switch (updated.status) {
      case "completed":
        this.runtime.release(taskId)
        this.runtime.publish({
          type: "task.completed",
          taskId,
          outputPath: updated.outputPath
        })
        break
      case "failed":
        this.runtime.release(taskId)
        this.runtime.publish({
          type: "task.failed",
          taskId,
          errorMessage: updated.errorMessage ?? "任务执行失败"
        })
        break
      case "cancelled":
        this.runtime.release(taskId)
        this.runtime.publish({
          type: "task.cancelled",
          taskId
        })
        break
      default:
        this.runtime.publish({
          type: "task.progress",
          taskId,
          status: updated.status,
          progress: updated.progress,
          stageMessage: updated.stageMessage
        })
    }

    return this.toDto(updated)
  }

  /**
   * 在单事务内全量覆写指定任务的原始转录字幕分句
   */
  async saveTranscriptSegments(taskId: string, segments: SubtitleSegment[]): Promise<void> {
    const [existing] = await this.database
      .select({ id: tasks.id })
      .from(tasks)
      .where(eq(tasks.id, taskId))
      .limit(1)
    if (!existing) {
      throw new HTTPException(404, { message: "任务不存在" })
    }

    // 单事务先清空旧分句再写入新分句，确保重试落库幂等且满足 (task_id, seq) 唯一约束
    await this.database.transaction(async (tx) => {
      await tx.delete(subtitleSegments).where(eq(subtitleSegments.taskId, taskId))
      if (segments.length > 0) {
        await tx.insert(subtitleSegments).values(
          segments.map((item) => ({
            taskId,
            seq: item.seq,
            startMs: item.startMs,
            endMs: item.endMs,
            sourceText: item.sourceText,
            translatedText: item.translatedText ?? null
          }))
        )
      }
    })
  }

  /**
   * 取消当前运行中的字幕任务：转发取消信号至任务端，若任务端已无运行实例则由服务端兜底置为已取消并释放互斥锁
   */
  async cancelTask(taskId: string): Promise<TaskDto> {
    const [existing] = await this.database.select().from(tasks).where(eq(tasks.id, taskId)).limit(1)

    if (!existing) {
      throw new HTTPException(404, { message: "任务不存在" })
    }

    if (this.runtime.getActiveTaskId() !== taskId) {
      throw new HTTPException(409, { message: "当前任务未在运行，无法取消" })
    }

    let cancelResult: WorkerCancelTaskResult
    try {
      cancelResult = await this.worker.cancelTask(taskId)
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      throw new HTTPException(502, { message: `取消任务失败，${message}`, cause: err })
    }

    // 重读最新记录，避免覆盖调用期间刚抵达的终态回调
    const [latest] = await this.database.select().from(tasks).where(eq(tasks.id, taskId)).limit(1)

    if (!latest) {
      this.runtime.release(taskId)
      throw new HTTPException(404, { message: "任务不存在" })
    }

    if (TERMINAL_STATUSES.has(latest.status)) {
      this.runtime.release(taskId)
      return this.toDto(latest)
    }

    // 若任务端已无对应运行实例（如任务端曾重启），由服务端兜底落库取消态并释放锁
    if (!cancelResult.cancelled) {
      const [cancelled] = await this.database
        .update(tasks)
        .set({
          status: "cancelled",
          stageMessage: "用户手动取消任务",
          updatedAt: new Date()
        })
        .where(eq(tasks.id, taskId))
        .returning()

      this.runtime.release(taskId)
      this.runtime.publish({
        type: "task.cancelled",
        taskId
      })
      return this.toDto(cancelled)
    }

    return this.toDto(latest)
  }

  /**
   * 删除非运行中的任务，级联清空其字幕分句并清理本地临时目录与数据目录内产物
   */
  async deleteTask(taskId: string): Promise<DeleteTaskResult> {
    const [existing] = await this.database.select().from(tasks).where(eq(tasks.id, taskId)).limit(1)

    if (!existing) {
      throw new HTTPException(404, { message: "任务不存在" })
    }

    // 禁止删除当前持有内存互斥锁的运行中任务，避免并发破坏执行中目录
    if (this.runtime.getActiveTaskId() === taskId) {
      throw new HTTPException(409, { message: "任务正在运行中，请先取消后再删除" })
    }

    // 单事务显式删除子表分句与任务记录，不依赖连接级外键开关
    await this.database.transaction(async (tx) => {
      await tx.delete(subtitleSegments).where(eq(subtitleSegments.taskId, taskId))
      await tx.delete(tasks).where(eq(tasks.id, taskId))
    })

    await this.cleanupTaskArtifacts(taskId, existing.outputPath)
    return { id: taskId }
  }

  /**
   * 清理任务在本地数据目录下的临时工作目录与字幕产物，不触碰原电影文件及外部导出目录
   */
  private async cleanupTaskArtifacts(taskId: string, outputPath: string | null): Promise<void> {
    const resolvedDataDir = path.resolve(this.dataDir ?? env.dataDir)
    const tasksRootDir = path.resolve(resolvedDataDir, "tasks")
    const taskDir = path.resolve(tasksRootDir, taskId)

    // 仅允许删除 tasks 目录下的直接子目录，防止非法 taskId 导致路径穿越
    if (path.dirname(taskDir) === tasksRootDir && isStrictlyWithinDir(tasksRootDir, taskDir)) {
      await fs.rm(taskDir, { recursive: true, force: true })
    }

    // 若输出产物位于本地数据目录内（排除 SQLite 数据库文件），同步删除
    if (outputPath?.trim()) {
      const resolvedOutput = path.resolve(outputPath)
      const resolvedDbPath = path.resolve(env.dbFilePath)
      if (
        isStrictlyWithinDir(resolvedDataDir, resolvedOutput) &&
        resolvedOutput !== resolvedDbPath
      ) {
        await fs.rm(resolvedOutput, { force: true })
      }
    }
  }

  /**
   * 结合当前内存互斥锁状态将数据库任务行映射为 TaskDto
   */
  private toDto(row: Task): TaskDto {
    return toTaskDto(row, this.runtime.getActiveTaskId() === row.id)
  }

  /**
   * 从影片路径提取不含扩展名的文件名作为默认任务标题
   */
  private parseFileName(sourcePath: string): string {
    const fileName = path.win32.basename(sourcePath)
    const lastDotIndex = fileName.lastIndexOf(".")
    if (lastDotIndex <= 0) return fileName
    return fileName.slice(0, lastDotIndex)
  }
}

export const taskService = new TaskService()
