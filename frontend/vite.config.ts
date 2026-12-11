// Vite build for the Mail Safehouse web UI.
//
// `npm run dev` proxies /api to a running backend: set MAILSAFEHOUSE_DEV_API
// (default https://localhost:8443). The production build lands in dist/,
// which the API image serves (see the root Dockerfile).
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import react from "@vitejs/plugin-react";
import { type Plugin, defineConfig } from "vite";

const api = process.env.MAILSAFEHOUSE_DEV_API ?? process.env.S365B_DEV_API ?? "https://localhost:8443";

/**
 * input-switch-polyfill fetches its stylesheet next to its own module at
 * runtime (`import.meta.resolve("./input-switch-polyfill.css")`), so the
 * built chunk in assets/ needs the CSS beside it.
 */
function switchPolyfillCss(): Plugin {
  return {
    name: "switch-polyfill-css",
    apply: "build",
    generateBundle() {
      const path = createRequire(import.meta.url).resolve(
        "input-switch-polyfill/input-switch-polyfill.css",
      );
      this.emitFile({
        type: "asset",
        fileName: "assets/input-switch-polyfill.css",
        source: readFileSync(path),
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), switchPolyfillCss()],
  build: { target: "es2022", sourcemap: true },
  server: {
    proxy: { "/api": { target: api, changeOrigin: true, secure: false } },
  },
});
