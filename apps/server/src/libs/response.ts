import type { ApiResponse } from "@subflow/shared"
import type { Context } from "hono"
import type { ContentfulStatusCode } from "hono/utils/http-status"

export type { ApiResponse }

export function ok<T>(ctx: Context, data: T, message = "ok", status: ContentfulStatusCode = 200) {
  const body: ApiResponse<T> = {
    code: status,
    message,
    data
  }

  return ctx.json(body, status)
}

export function fail(
  ctx: Context,
  message: string,
  status: ContentfulStatusCode = 400,
  code: number = status
) {
  const body: ApiResponse<null> = {
    code,
    message,
    data: null
  }
  return ctx.json(body, status)
}
