import { TASK_STATUSES, z } from "@subflow/shared"
import { Hono } from "hono"

import { ok } from "#src/libs/response"
import { zValidator } from "#src/libs/validator"
import { taskService } from "#src/services/task-service"

const taskProgressCallbackSchema = z.object({
  status: z.enum(TASK_STATUSES),
  progress: z.number().int().min(0).max(100),
  stageMessage: z.string().nullable().optional(),
  outputPath: z.string().nullable().optional(),
  errorMessage: z.string().nullable().optional()
})

const subtitleSegmentInputSchema = z
  .object({
    seq: z.number().int().positive(),
    startMs: z.number().int().nonnegative(),
    endMs: z.number().int().nonnegative(),
    sourceText: z.string().trim().min(1, "分句原文不能为空"),
    translatedText: z.string().nullable().default(null)
  })
  .refine((segment) => segment.endMs >= segment.startMs, {
    message: "结束时间不能早于开始时间",
    path: ["endMs"]
  })

const saveTranscriptSchema = z.object({
  segments: z.array(subtitleSegmentInputSchema)
})

export const internalTasksRoute = new Hono()

internalTasksRoute
  .post("/:id/progress", zValidator("json", taskProgressCallbackSchema), async (ctx) => {
    const taskId = ctx.req.param("id")
    const body = ctx.req.valid("json")
    const task = await taskService.handleProgressCallback(taskId, body)
    return ok(ctx, task)
  })
  .put("/:id/transcript", zValidator("json", saveTranscriptSchema), async (ctx) => {
    const taskId = ctx.req.param("id")
    const body = ctx.req.valid("json")
    await taskService.saveTranscriptSegments(taskId, body.segments)
    return ok(ctx, { count: body.segments.length })
  })
