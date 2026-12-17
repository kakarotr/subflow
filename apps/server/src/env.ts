import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"

import dotenv from "dotenv"

// 指向 Monorepo 根目录 subflow/
export const rootDir = fileURLToPath(new URL("../../..", import.meta.url))

dotenv.config({ path: path.resolve(rootDir, ".env") })

const dataDir = path.resolve(rootDir, process.env.DATA_DIR || "./data")
fs.mkdirSync(dataDir, { recursive: true })

const dbFilePath = path.join(dataDir, "subflow.db")
// libsql 本地文件需要 file: 前缀，统一转成正斜杠以兼容 Windows 盘符路径；测试环境可通过 SUBFLOW_DB_URL 切至 :memory:
const dbUrl = process.env.SUBFLOW_DB_URL || `file:${dbFilePath.replace(/\\/g, "/")}`

const rawMediaRootDir = process.env.MEDIA_ROOT_DIR?.trim()
const mediaRootDir = rawMediaRootDir ? path.resolve(rootDir, rawMediaRootDir) : null

export const env = {
  port: Number(process.env.SERVER_PORT) || 3001,
  workerUrl: process.env.WORKER_URL || "http://127.0.0.1:8001",
  dataDir,
  dbFilePath,
  dbUrl,
  mediaRootDir
}
