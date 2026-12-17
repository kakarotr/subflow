import type { MediaBrowseResult, MediaEntry, MediaProbeResult } from "@subflow/shared"

import fs from "node:fs/promises"
import path from "node:path"

import { HTTPException } from "hono/http-exception"

import { env } from "#src/env"

import { workerClient, type WorkerClient } from "./worker-client"

const VIDEO_EXTENSIONS = new Set([".mkv", ".mp4", ".mov", ".avi", ".m4v", ".ts", ".m2ts", ".webm"])

/**
 * 判断目标路径是否位于根目录边界内
 */
function isWithinRoot(rootPath: string, targetPath: string): boolean {
  const relative = path.relative(rootPath, targetPath)
  return relative !== ".." && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative)
}

/**
 * 管理本地媒体目录浏览与音轨探测的服务
 */
export class MediaService {
  constructor(
    private readonly worker: WorkerClient = workerClient,
    private readonly mediaRootDir?: string | null
  ) {}

  /**
   * 安全浏览预设媒体根目录下的子目录与常见视频文件
   */
  async browse(targetPath?: string): Promise<MediaBrowseResult> {
    const configuredRootDir = this.mediaRootDir !== undefined ? this.mediaRootDir : env.mediaRootDir
    if (!configuredRootDir) {
      throw new HTTPException(400, { message: "未配置默认媒体目录 MEDIA_ROOT_DIR" })
    }

    const realRoot = await this.resolveExistingDirectory(
      configuredRootDir,
      "媒体根目录无效或者不存在"
    )

    // 先按词法路径拦截显式越界请求，再解析软链接防止逃逸
    const rawTarget = targetPath?.trim()
    const resolvedTarget = rawTarget ? path.resolve(realRoot, rawTarget) : realRoot
    if (!isWithinRoot(realRoot, resolvedTarget)) {
      throw new HTTPException(400, { message: "禁止访问媒体根目录之外的路径" })
    }

    const realTarget = await this.resolveExistingDirectory(
      resolvedTarget,
      "目标目录不存在或不可访问"
    )
    if (!isWithinRoot(realRoot, realTarget)) {
      throw new HTTPException(400, { message: "禁止访问媒体根目录之外的路径" })
    }

    const dirents = await fs.readdir(realTarget, { withFileTypes: true })
    const entries: MediaEntry[] = []

    for (const dirent of dirents) {
      // 跳过隐藏文件与 macOS AppleDouble 元数据文件
      if (dirent.name.startsWith(".")) continue

      const fullPath = path.join(realTarget, dirent.name)
      const entry = await this.toMediaEntry(dirent.name, fullPath, realRoot)
      if (entry) {
        entries.push(entry)
      }
    }

    // 目录优先、同名按自然顺序排列
    entries.sort((a, b) => {
      if (a.kind !== b.kind) {
        return a.kind === "directory" ? -1 : 1
      }
      return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" })
    })

    return {
      rootPath: realRoot,
      currentPath: realTarget,
      parentPath: realTarget === realRoot ? null : path.dirname(realTarget),
      entries
    }
  }

  /**
   * 校验本地电影文件存在后，转发任务端执行 ffprobe 探测音轨
   */
  async probe(sourcePath: string): Promise<MediaProbeResult> {
    const trimmedPath = sourcePath.trim()
    if (!trimmedPath) {
      throw new HTTPException(400, { message: "无效的文件路径" })
    }

    let stats
    try {
      stats = await fs.stat(trimmedPath)
    } catch {
      throw new HTTPException(404, { message: "电影文件不存在" })
    }

    if (!stats.isFile()) {
      throw new HTTPException(400, { message: "指定路径不是有效的视频文件" })
    }

    try {
      return await this.worker.probeMedia(trimmedPath)
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      throw new HTTPException(502, { message: `音轨探测失败，${message}`, cause: err })
    }
  }

  /**
   * 解析并校验路径为真实存在的目录
   */
  private async resolveExistingDirectory(dirPath: string, errorMessage: string): Promise<string> {
    try {
      const realPath = await fs.realpath(dirPath)
      const stats = await fs.stat(realPath)
      if (!stats.isDirectory()) {
        throw new HTTPException(400, { message: errorMessage })
      }
      return realPath
    } catch (err) {
      if (err instanceof HTTPException) throw err
      throw new HTTPException(400, { message: errorMessage, cause: err })
    }
  }

  /**
   * 将目录项转换为前端展示的 MediaEntry，过滤非视频文件与越界软链接
   */
  private async toMediaEntry(
    name: string,
    fullPath: string,
    realRoot: string
  ): Promise<MediaEntry | null> {
    try {
      const realEntryPath = await fs.realpath(fullPath)
      if (!isWithinRoot(realRoot, realEntryPath)) {
        return null
      }

      const stats = await fs.stat(realEntryPath)
      if (stats.isDirectory()) {
        return {
          name,
          path: realEntryPath,
          kind: "directory"
        }
      }

      if (stats.isFile() && VIDEO_EXTENSIONS.has(path.extname(name).toLowerCase())) {
        return {
          name,
          path: realEntryPath,
          kind: "video",
          size: stats.size
        }
      }

      return null
    } catch {
      // 忽略损坏的软链接或无权限读取的条目
      return null
    }
  }
}

export const mediaService = new MediaService()
