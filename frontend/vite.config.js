import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig(({ mode }) => {
  const target =
    loadEnv(mode, process.cwd()).VITE_API_BASE_URL || "http://127.0.0.1:5000";
  const server = {
    host: "127.0.0.1",
    port: 5176,
    strictPort: true,
    cors: false,
    proxy: { "/api": target },
  };
  return { plugins: [react()], server, preview: server };
});
