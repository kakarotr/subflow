import { z } from "zod"

import type { AudioTrack } from "./task"

export const mediaBrowseQuerySchema = z.object({
  path: z.string().trim().optional()
})

export const probeMediaSchema = z.object({
  sourcePath: z.string().trim().min(1, "无效的文件路径")
})

export interface MediaEntry {
  name: string
  path: string
  kind: "directory" | "video"
  size?: number
}

export interface MediaBrowseResult {
  rootPath: string
  currentPath: string
  parentPath: string | null
  entries: MediaEntry[]
}

export interface MediaProbeResult {
  sourcePath: string
  tracks: AudioTrack[]
  recommendedTrackIndex: number | null
}

export type MediaBrowseQuery = z.infer<typeof mediaBrowseQuerySchema>
export type ProbeMedia = z.infer<typeof probeMediaSchema>