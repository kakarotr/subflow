import { mediaBrowseQuerySchema, probeMediaSchema } from "@subflow/shared"
import { Hono } from "hono"

import { ok } from "#src/libs/response"
import { zValidator } from "#src/libs/validator"
import { mediaService } from "#src/services"

export const mediaRoute = new Hono()

mediaRoute
  .get("/browse", zValidator("query", mediaBrowseQuerySchema), async (ctx) => {
    const query = ctx.req.valid("query")
    const result = await mediaService.browse(query.path)
    return ok(ctx, result)
  })
  .post("/probe", zValidator("json", probeMediaSchema), async (ctx) => {
    const body = ctx.req.valid("json")
    const result = await mediaService.probe(body.sourcePath)
    return ok(ctx, result)
  })
