import { defineConfig } from "tsdown"

export default defineConfig({
  entry: ["src/index.ts"],
  format: ["esm"],
  platform: "node",
  outDir: "dist",
  dts: false,
  clean: true,
  outExtensions: () => ({ js: ".js" }),
  deps: {
    neverBundle: true
  }
})
