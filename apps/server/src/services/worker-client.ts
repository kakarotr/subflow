import type { MediaProbeResult } from "@subflow/shared"

import { env } from "#src/env"

export interface WorkerHealth {
  status: string
  asrProvider: string
  asrModel: string
  ffmpegAvailable: boolean
  cudaAvailable: boolean
}

export interface WorkerCancelTaskResult {
  taskId: string
  cancelled: boolean
}

/**
 * 用于与本地 Python Worker 通信的 HTTP 客户端
 */
export class WorkerClient {
  constructor(private readonly baseUrl: string = env.workerUrl) {}

  /**
   * 探测 Worker 健康检查端点，不可达时返回 null
   */
  async checkHealth(): Promise<WorkerHealth | null> {
    try {
      const response = await fetch(`${this.baseUrl}/health`, {
        signal: AbortSignal.timeout(2000)
      })

      if (!response.ok) {
        return null
      }

      return (await response.json()) as WorkerHealth
    } catch {
      return null
    }
  }

  /**
   * 通知任务端接收并异步执行指定字幕生成任务。
   */
  async startTask(payload: {
    taskId: string
    sourcePath: string
    audioTrackIndex?: number | null
  }): Promise<void> {
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}/tasks`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          taskId: payload.taskId,
          sourcePath: payload.sourcePath,
          audioTrackIndex: payload.audioTrackIndex ?? null
        }),
        signal: AbortSignal.timeout(5000)
      })
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      throw new Error(`Failed to reach worker: ${message}`, { cause: err })
    }

    if (!response.ok) {
      const detail = await response.text().catch(() => "")
      throw new Error(`Worker returned ${response.status}${detail ? `: ${detail}` : ""}`)
    }
  }

  /**
   * 通知任务端取消指定运行中的字幕生成任务
   */
  async cancelTask(taskId: string): Promise<WorkerCancelTaskResult> {
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}/tasks/${encodeURIComponent(taskId)}/cancel`, {
        method: "POST",
        signal: AbortSignal.timeout(10_000)
      })
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      throw new Error(`Failed to reach worker: ${message}`, { cause: err })
    }

    if (!response.ok) {
      const detail = await response.text().catch(() => "")
      throw new Error(`Worker returned ${response.status}${detail ? `: ${detail}` : ""}`)
    }

    return (await response.json()) as WorkerCancelTaskResult
  }

  /**
   * 调用任务端 ffprobe 探测本地视频文件的全部 Audio Track 元数据
   */
  async probeMedia(sourcePath: string): Promise<MediaProbeResult> {
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}/media/probe`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ sourcePath }),
        signal: AbortSignal.timeout(10_000)
      })
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      throw new Error(`Failed to reach worker: ${message}`, { cause: err })
    }

    if (!response.ok) {
      const detail = await response.text().catch(() => "")
      throw new Error(`Worker returned ${response.status}${detail ? `: ${detail}` : ""}`)
    }

    return (await response.json()) as MediaProbeResult
  }
}

export const workerClient = new WorkerClient()
