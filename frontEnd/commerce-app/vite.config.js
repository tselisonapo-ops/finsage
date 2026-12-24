import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

// ─────────────────────────────────────────────────────────────
// FinSage Commerce — standalone Vite app (mirrors ops-app / pos-app
// build conventions).
//
//   Dev:  http://127.0.0.1:5175/commerce/   (API proxied to :5000)
//   Prod: served by Nginx under /commerce/  (same origin as the API)
//
// Two HTML entries:
//   index.html     → the Commerce workspace itself
//   launcher.html  → simulated FinSage dashboard used by the standalone
//                    demo to demonstrate the launcher / token handoff
//                    (in production the tile lives in dashboard.js —
//                    see integration/DASHBOARD_PATCH.md)
// ─────────────────────────────────────────────────────────────
export default defineConfig({
  plugins: [react()],
  base: "/commerce/",
  server: {
    port: 5175,
    strictPort: true,
    host: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:5000",
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    assetsDir: "assets",
    sourcemap: false,
    chunkSizeWarningLimit: 1600,
    rollupOptions: {
      input: {
        main: fileURLToPath(new URL("./index.html", import.meta.url)),
        launcher: fileURLToPath(new URL("./launcher.html", import.meta.url)),
      },
    },
  },
});
