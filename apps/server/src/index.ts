import { serve } from "@hono/node-server"

import { app } from "./app"
import { env } from "./env"

const server = serve(
  {
    fetch: app.fetch,
    hostname: "127.0.0.1",
    port: env.port
  },
  (info) => {
    console.log(`Server listening on http://${info.address}:${info.port}`)
  }
)

function shutdown() {
  server.close(() => process.exit(0))
}

process.on("SIGINT", shutdown)
process.on("SIGTERM", shutdown)
