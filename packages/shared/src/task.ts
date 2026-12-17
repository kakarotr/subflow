import { z } from "zod"

export const TASK_STATUSES = [
  "pending",
  "extracting",
  "transcribing",
  "translating",
  "completed",
  "failed",
  "cancelled"
] as const

export type TaskStatus = (typeof TASK_STATUSES)[number]

// index 对应 ffprobe 容器原始流索引（stream.index，供 ffmpeg -map 0:<index> 使用）；isDefault 表示容器原始默认标记
export const audioTrackSchema = z.object({
  index: z.number().int().nonnegative(),
  codec: z.string(),
  language: z.string().nullable(),
  title: z.string().nullable(),
  channels: z.number().int().positive().nullable(),
  isDefault: z.boolean()
})

export type AudioTrack = z.infer<typeof audioTrackSchema>

export const movieGlossaryEntrySchema = z.object({
  source: z.string().trim().min(1, "专有名词原文不能为空"),
  target: z.string().trim().min(1, "专有名词译法不能为空")
})

export type MovieGlossaryEntry = z.infer<typeof movieGlossaryEntrySchema>

export const movieContextSchema = z.object({
  title: z.string().trim().optional(),
  synopsis: z.string().trim().optional(),
  glossary: z.array(movieGlossaryEntrySchema).optional()
})

export type MovieContext = z.infer<typeof movieContextSchema>

export interface SubtitleSegment {
  seq: number
  startMs: number
  endMs: number
  sourceText: string
  translatedText: string | null
}

export interface TaskDto {
  id: string
  title: string
  sourcePath: string
  outputPath: string | null
  status: TaskStatus
  isActive: boolean
  progress: number
  stageMessage: string | null
  audioTrackIndex: number | null
  audioTrackMeta: AudioTrack | null
  enableVocalSeparation: boolean
  autoSaveSubtitle: boolean
  movieContext: MovieContext | null
  errorMessage: string | null
  createdAt: string
  updatedAt: string
}

export interface TaskProgressSseEvent {
  type: "task.progress"
  taskId: string
  status: TaskStatus
  progress: number
  stageMessage: string | null
}

export interface TaskCompletedSseEvent {
  type: "task.completed"
  taskId: string
  outputPath: string | null
}

export interface TaskFailedSseEvent {
  type: "task.failed"
  taskId: string
  errorMessage: string
}

export interface TaskCancelledSseEvent {
  type: "task.cancelled"
  taskId: string
}

export type TaskSseEvent =
  | TaskProgressSseEvent
  | TaskCompletedSseEvent
  | TaskFailedSseEvent
  | TaskCancelledSseEvent

export const createTaskSchema = z.object({
  sourcePath: z.string().trim().min(1, "无效的文件路径"),
  title: z.string().trim().optional(),
  audioTrackIndex: z.number().int().nonnegative().optional(),
  audioTrackMeta: audioTrackSchema.optional(),
  enableVocalSeparation: z.boolean().optional(),
  autoSaveSubtitle: z.boolean().optional(),
  movieContext: movieContextSchema.optional()
})

export type CreateTaskInput = z.infer<typeof createTaskSchema>

export interface DeleteTaskResult {
  id: string
}
