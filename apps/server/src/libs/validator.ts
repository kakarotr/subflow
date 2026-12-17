import type { ValidationTargets } from "hono"

import { z } from "@subflow/shared"
import { HTTPException } from "hono/http-exception"
import { validator } from "hono/validator"

/**
 * 使用 Zod 校验指定目标的请求数据，失败时抛出 400 HTTPException
 */
export function zValidator<T extends z.ZodType, Target extends keyof ValidationTargets>(
  target: Target,
  schema: T
) {
  return validator(target, (value): z.output<T> => {
    const result = schema.safeParse(value)
    if (!result.success) {
      const issue = result.error.issues[0]
      const message = issue
        ? `${issue.path.join(".") || "请求参数"}: ${issue.message}`
        : "请求参数校验失败"
      throw new HTTPException(400, { message })
    }
    return result.data
  })
}
