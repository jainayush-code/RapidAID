import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Docker Compose sets this; the browser only ever talks to the web app's own address.
const api = process.env.API_PROXY ?? "http://localhost:8000";
const tracking = process.env.TRACKING_PROXY ?? "http://localhost:8001";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": api, "/health": api, "/ws": { target: tracking, ws: true } },
    // File events do not cross from Windows into a container, so poll.
    watch: { usePolling: process.env.POLL_FILES === "true" },
  },
  test: { environment: "jsdom" },
});
