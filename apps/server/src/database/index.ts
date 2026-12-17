import { createClient } from "@libsql/client"
import { drizzle } from "drizzle-orm/libsql"

import { env } from "../env"
import * as schema from "./schema"

export const sqliteClient = createClient({ url: env.dbUrl })
export const db = drizzle(sqliteClient, { schema })

export type AppDatabase = typeof db
