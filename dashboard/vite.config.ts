/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/forrt_notify/dashboard/static",
    emptyOutDir: true,
    // ECharts is one ~540 kB chunk even tree-shaken; fine for a local tool.
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: { manualChunks: (id) => (/node_modules\/(echarts|zrender)\//.test(id) ? "echarts" : undefined) },
    },
  },
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["src/test-setup.ts"],
  },
});
