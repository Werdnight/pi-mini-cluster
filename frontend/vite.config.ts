import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Локальная разработка: /api проксируется на backend (в Compose это делает Caddy).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      "/metrics": { target: "http://localhost:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
