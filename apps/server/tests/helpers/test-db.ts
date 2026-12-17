import { sqliteClient } from "#src/database"

const CREATE_TASKS_TABLE_SQL = `
  CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL,
    source_path TEXT NOT NULL,
    output_path TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    progress INTEGER NOT NULL DEFAULT 0,
    stage_message TEXT,
    audio_track_index INTEGER,
    audio_track_meta TEXT,
    enable_vocal_separation INTEGER NOT NULL DEFAULT 1,
    auto_save_subtitle INTEGER NOT NULL DEFAULT 0,
    movie_context TEXT,
    error_message TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
  )
`

const CREATE_SUBTITLE_SEGMENTS_TABLE_SQL = `
  CREATE TABLE IF NOT EXISTS subtitle_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    source_text TEXT NOT NULL,
    translated_text TEXT
  )
`

const CREATE_SUBTITLE_SEGMENTS_INDEX_SQL = `
  CREATE UNIQUE INDEX IF NOT EXISTS subtitle_segments_task_seq_idx
  ON subtitle_segments (task_id, seq)
`

/**
 * 初始化表结构并清空当前内存测试 SQLite 连接中的全部数据
 */
export async function resetTestDatabase() {
  // 清空测试数据前确保开启外键级联并创建所需数据表
  await sqliteClient.execute("PRAGMA foreign_keys = ON")
  await sqliteClient.execute(CREATE_TASKS_TABLE_SQL)
  await sqliteClient.execute(CREATE_SUBTITLE_SEGMENTS_TABLE_SQL)
  await sqliteClient.execute(CREATE_SUBTITLE_SEGMENTS_INDEX_SQL)
  await sqliteClient.execute("DELETE FROM subtitle_segments")
  await sqliteClient.execute("DELETE FROM tasks")
}
