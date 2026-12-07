import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../backend/testpilot/web", emptyOutDir: true },
  server: { proxy: { "/api": "http://127.0.0.1:8470", "/mcp": "http://127.0.0.1:8470" } },
});
