import { defineConfig } from "vite";

export default defineConfig({
  esbuild: { jsx: "automatic" },
  // Keep the build independent of PostCSS configuration in parent folders.
  css: { postcss: { plugins: [] } },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8001",
      "/qr.png": "http://127.0.0.1:8001",
    },
  },
});
