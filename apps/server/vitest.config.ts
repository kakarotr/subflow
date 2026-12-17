import path from "node:path"

import { defineConfig } from "vitest/config"

export default defineConfig({
  resolve: {
    alias: {
      "#src": path.resolve(import.meta.dirname, "src")
    }
  },
  test: {
    environment: "node",
    env: {
      SUBFLOW_DB_URL: ":memory:"
    }
  }
})
