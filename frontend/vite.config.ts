/// <reference types="vitest/config" />
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  // Dev-only: forwards API and SignalR hub requests to the backend (`npm run dev:local`, `npm run dev:demo`), so local development
  // makes same-origin calls regardless of the backend's CORS settings.
  const proxyTarget = loadEnv(mode, process.cwd(), "NEXUS_").NEXUS_API_PROXY_TARGET;

  return {
    plugins: [react()],
    server: {
      // Entra ID only redirects back to registered URIs, so the dev port must not drift.
      port: 5173,
      strictPort: true,
      proxy: proxyTarget
        ? {
            "/api/v1": { target: proxyTarget, changeOrigin: true, secure: true },
            "/hubs": { target: proxyTarget, changeOrigin: true, secure: true, ws: true },
          }
        : undefined,
    },
    test: {
      globals: true,
      environment: "jsdom",
      setupFiles: ["./src/test/setupTests.ts"],
      // Full-app integration tests (router + store + MSW + userEvent typing) need more than 5s cold.
      testTimeout: 15_000,
      css: { modules: { classNameStrategy: "non-scoped" } },
      // Unit = pure logic/hook/api tests (*.test.ts); integration = full-app render tests (*.test.tsx).
      projects: [
        {
          extends: true,
          test: { name: "unit", include: ["src/**/*.test.ts"] },
        },
        {
          extends: true,
          test: { name: "integration", include: ["src/**/*.test.tsx"] },
        },
      ],
      coverage: {
        provider: "v8",
        include: ["src/**/*.{ts,tsx}"],
        exclude: [
          "src/test/**",
          "src/**/*.test.{ts,tsx}",
          "src/main.tsx",
          "src/**/index.ts",
          "src/**/*.d.ts",
        ],
        reporter: ["text-summary", "cobertura", "html"],
        thresholds: { lines: 70, branches: 70, functions: 70, statements: 70 },
      },
    },
  };
});
