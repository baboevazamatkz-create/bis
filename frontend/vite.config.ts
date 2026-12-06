import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
// @ts-expect-error build metadata helper runs in Node
import { buildInfo } from "./build-info.mjs";

const identity = buildInfo(fileURLToPath(new URL("..", import.meta.url)).replace(/[\\/]$/, ""));

export default defineConfig(({ mode }) => ({
  base: mode === "block-preview" ? "./" : "/",
  ...(mode === "block-preview" ? { envDir: false, publicDir: false } : {}),
  build: { rollupOptions: { input: mode === "block-preview"
    ? { block: fileURLToPath(new URL("./new-block.html", import.meta.url)) }
    : { main: fileURLToPath(new URL("./index.html", import.meta.url)), block: fileURLToPath(new URL("./new-block.html", import.meta.url)) } } },
  define: { __BIS_BUILD__: JSON.stringify(identity) },
  plugins: [react(), {
    name: "bis-build-identity",
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "build-info.json", source: JSON.stringify(identity) });
    },
  }],
  server: {
    port: 5173,
    proxy: { "/api": process.env.BIS_API_URL ?? "http://localhost:8000" },
  },
}));
