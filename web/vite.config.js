import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8765",
      "/connect": "http://localhost:8765",
      "/oauth": "http://localhost:8765",
      "/healthz": "http://localhost:8765"
    }
  }
});
