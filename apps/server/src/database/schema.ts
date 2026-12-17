import type { AudioTrack, MovieContext, TaskStatus } from "@subflow/shared"

import { integer, sqliteTable, text, uniqueIndex } from "drizzle-orm/sqlite-core"

export const tasks = sqliteTable("tasks", {
  id: text("id").primaryKey(),
  title: text("title").notNull(),
  sourcePath: text("source_path").notNull(),
  outputPath: text("output_path"),
  status: text("status").$type<TaskStatus>().notNull().default("pending"),
  progress: integer("progress").notNull().default(0),
  stageMessage: text("stage_message"),
  audioTrackIndex: integer("audio_track_index"),
  audioTrackMeta: text("audio_track_meta", { mode: "json" }).$type<AudioTrack>(),
  enableVocalSeparation: integer("enable_vocal_separation", { mode: "boolean" })
    .notNull()
    .default(true),
  autoSaveSubtitle: integer("auto_save_subtitle", { mode: "boolean" }).notNull().default(false),
  movieContext: text("movie_context", { mode: "json" }).$type<MovieContext>(),
  errorMessage: text("error_message"),
  createdAt: integer("created_at", { mode: "timestamp_ms" }).notNull(),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" }).notNull()
})

export const subtitleSegments = sqliteTable(
  "subtitle_segments",
  {
    id: integer("id").primaryKey({ autoIncrement: true }),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    seq: integer("seq").notNull(),
    startMs: integer("start_ms").notNull(),
    endMs: integer("end_ms").notNull(),
    sourceText: text("source_text").notNull(),
    translatedText: text("translated_text")
  },
  (table) => [uniqueIndex("subtitle_segments_task_seq_idx").on(table.taskId, table.seq)]
)

export type Task = typeof tasks.$inferSelect
export type NewTask = typeof tasks.$inferInsert
export type SubtitleSegmentRow = typeof subtitleSegments.$inferSelect
export type NewSubtitleSegmentRow = typeof subtitleSegments.$inferInsert
