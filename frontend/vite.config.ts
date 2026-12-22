import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server proxies:
//   /api   -> your existing FastAPI backend (no CORS problems)
//   /delta -> Delta Exchange India production REST (for candle history, no CORS problems)
export default defineConfig({
  plugins: [react()],
  test: { environment: "jsdom", globals: true, setupFiles: ["./src/test/setup.ts"] },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true, ws: true },
      "/delta": {
        target: "https://api.india.delta.exchange",
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/delta/, ""),
      },
    },
  },
});
