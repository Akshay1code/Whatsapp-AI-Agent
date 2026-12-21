import { defineConfig } from "@playwright/test";
export default defineConfig({
  timeout: 90000,
  use: {
    baseURL: "http://127.0.0.1:5192",
    channel: process.env.BROWSER_CHANNEL,
  },
});
