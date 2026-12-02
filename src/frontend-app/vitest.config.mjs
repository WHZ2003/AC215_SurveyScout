// Unit tests of the frontend (MS4): the API client and the three pages, in jsdom with no server.
//   npm test            run once
//   npm run coverage    run once with the coverage table and its floor
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) }, // as in jsconfig.json
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{js,jsx}"],
    setupFiles: ["./vitest.setup.mjs"],
    restoreMocks: true,
    coverage: {
      provider: "v8",
      include: ["src/**/*.{js,jsx}"],
      exclude: ["src/**/*.test.{js,jsx}", "src/app/layout.jsx"],
      reporter: ["text", "json-summary"],
      thresholds: { lines: 85 }, // the same floor as the Python services
    },
  },
});
