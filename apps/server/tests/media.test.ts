import type { ApiResponse, MediaBrowseResult, MediaProbeResult } from "@subflow/shared"

import fs from "node:fs/promises"
import os from "node:os"
import path from "node:path"

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { app } from "#src/app"
import { env } from "#src/env"
import { workerClient } from "#src/services/worker-client"

describe("Media browsing and probing API", () => {
  const originalMediaRootDir = env.mediaRootDir
  let workspaceDir = ""
  let mediaRootDir = ""
  let outsideDir = ""

  beforeEach(async () => {
    workspaceDir = await fs.mkdtemp(path.join(os.tmpdir(), "subflow-media-test-"))
    mediaRootDir = path.join(workspaceDir, "movies")
    outsideDir = path.join(workspaceDir, "outside")
    await fs.mkdir(mediaRootDir, { recursive: true })
    await fs.mkdir(outsideDir, { recursive: true })
    env.mediaRootDir = mediaRootDir
  })

  afterEach(async () => {
    env.mediaRootDir = originalMediaRootDir
    vi.restoreAllMocks()
    if (workspaceDir) {
      await fs.rm(workspaceDir, { recursive: true, force: true })
    }
  })

  it("returns 400 when MEDIA_ROOT_DIR is not configured", async () => {
    env.mediaRootDir = null

    const response = await app.request("/api/media/browse")
    const body = (await response.json()) as ApiResponse<null>

    expect(response.status).toBe(400)
    expect(body.code).toBe(400)
    expect(body.message).toContain("MEDIA_ROOT_DIR")
  })

  it("lists subdirectories and video files while filtering hidden and non-video files", async () => {
    const subDir = path.join(mediaRootDir, "Italian Classics")
    await fs.mkdir(subDir)
    await fs.writeFile(path.join(mediaRootDir, "cinema-paradiso.mkv"), "fake-video")
    await fs.writeFile(path.join(mediaRootDir, "roma.MP4"), "fake-mp4")
    await fs.writeFile(path.join(mediaRootDir, "notes.txt"), "ignore")
    await fs.writeFile(path.join(mediaRootDir, ".DS_Store"), "ignore")
    await fs.writeFile(path.join(subDir, "amarcord.mkv"), "sub-video")

    const realRoot = await fs.realpath(mediaRootDir)
    const realSubDir = await fs.realpath(subDir)

    const rootRes = await app.request("/api/media/browse")
    const rootBody = (await rootRes.json()) as ApiResponse<MediaBrowseResult>

    expect(rootRes.status).toBe(200)
    expect(rootBody.code).toBe(200)
    expect(rootBody.data).toEqual({
      rootPath: realRoot,
      currentPath: realRoot,
      parentPath: null,
      entries: [
        {
          name: "Italian Classics",
          path: realSubDir,
          kind: "directory"
        },
        {
          name: "cinema-paradiso.mkv",
          path: path.join(realRoot, "cinema-paradiso.mkv"),
          kind: "video",
          size: 10
        },
        {
          name: "roma.MP4",
          path: path.join(realRoot, "roma.MP4"),
          kind: "video",
          size: 8
        }
      ]
    })

    // 浏览子目录时应返回 parentPath 指向根目录
    const subRes = await app.request(
      `/api/media/browse?path=${encodeURIComponent("Italian Classics")}`
    )
    const subBody = (await subRes.json()) as ApiResponse<MediaBrowseResult>

    expect(subRes.status).toBe(200)
    expect(subBody.data.currentPath).toBe(realSubDir)
    expect(subBody.data.parentPath).toBe(realRoot)
    expect(subBody.data.entries).toEqual([
      {
        name: "amarcord.mkv",
        path: path.join(realSubDir, "amarcord.mkv"),
        kind: "video",
        size: 9
      }
    ])
  })

  it("blocks lexical path traversal and symlinks escaping MEDIA_ROOT_DIR", async () => {
    await fs.writeFile(path.join(outsideDir, "secret.mkv"), "secret")
    const escapedLinkDir = path.join(mediaRootDir, "escape-link")
    await fs.symlink(outsideDir, escapedLinkDir)

    // 校验 ../、../outside 及根目录外绝对路径均被 400 拦截
    for (const maliciousPath of ["..", "../outside", outsideDir]) {
      const res = await app.request(`/api/media/browse?path=${encodeURIComponent(maliciousPath)}`)
      expect(res.status).toBe(400)
    }

    // 校验指向根目录之外的软链接既不会出现在目录列表中，也不能被直接进入
    const listRes = await app.request("/api/media/browse")
    const listBody = (await listRes.json()) as ApiResponse<MediaBrowseResult>
    expect(listRes.status).toBe(200)
    expect(listBody.data.entries).toEqual([])

    const enterLinkRes = await app.request(
      `/api/media/browse?path=${encodeURIComponent("escape-link")}`
    )
    expect(enterLinkRes.status).toBe(400)
  })

  it("validates local file existence and proxies audio track probing to worker", async () => {
    const moviePath = path.join(mediaRootDir, "la-dolce-vita.mkv")
    await fs.writeFile(moviePath, "video-bytes")

    const expectedProbe: MediaProbeResult = {
      sourcePath: moviePath,
      tracks: [
        {
          index: 1,
          codec: "dts",
          language: "ita",
          title: "Italian Original",
          channels: 6,
          isDefault: true
        }
      ],
      recommendedTrackIndex: 1
    }
    const probeSpy = vi.spyOn(workerClient, "probeMedia").mockResolvedValue(expectedProbe)

    // 空路径返回 400、不存在文件返回 404、目录路径返回 400，均不触发任务端
    const blankRes = await app.request("/api/media/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: "   " })
    })
    expect(blankRes.status).toBe(400)

    const missingRes = await app.request("/api/media/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: path.join(mediaRootDir, "missing.mkv") })
    })
    expect(missingRes.status).toBe(404)

    const dirRes = await app.request("/api/media/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: mediaRootDir })
    })
    expect(dirRes.status).toBe(400)
    expect(probeSpy).not.toHaveBeenCalled()

    // 真实文件存在时去除首尾空白后转发任务端
    const okRes = await app.request("/api/media/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: `  ${moviePath}  ` })
    })
    const okBody = (await okRes.json()) as ApiResponse<MediaProbeResult>

    expect(okRes.status).toBe(200)
    expect(okBody).toEqual({
      code: 200,
      message: "ok",
      data: expectedProbe
    })
    expect(probeSpy).toHaveBeenCalledTimes(1)
    expect(probeSpy).toHaveBeenCalledWith(moviePath)

    // 任务端探测失败时映射为 502
    probeSpy.mockRejectedValueOnce(new Error("ffprobe crashed"))
    const errRes = await app.request("/api/media/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sourcePath: moviePath })
    })
    const errBody = (await errRes.json()) as ApiResponse<null>

    expect(errRes.status).toBe(502)
    expect(errBody.message).toContain("ffprobe crashed")
  })
})
