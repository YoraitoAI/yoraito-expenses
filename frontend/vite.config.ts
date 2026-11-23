import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The build goes straight into the Python package, where the daemon serves it from (webauth.add_ui).
//
// Develop against the built UI served by the daemon (`npm run build -- --watch`, then `yoraito-expenses open`):
// the daemon only trusts its own origin, so the Vite dev server on another port cannot sign in.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/yoraito_expenses/static", emptyOutDir: true },
  test: { environment: "node" },
});
