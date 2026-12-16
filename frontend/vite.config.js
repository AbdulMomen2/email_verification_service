import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [tailwindcss()],
  esbuild: { jsx: "automatic" },
  build: {
    chunkSizeWarningLimit: 700,
    rollupOptions: {
      // framer-motion ships "use client" directives that are irrelevant to a client-only bundle.
      onwarn(warning, warn) {
        if (warning.code !== "MODULE_LEVEL_DIRECTIVE") warn(warning);
      },
      output: {
        manualChunks: { react: ["react", "react-dom"], feral: ["feral-blob", "pullcord", "torph/react", "motion"] },
      },
    },
  },
  server: {
    // `npm run dev` talks to the FastAPI server started on port 8766.
    proxy: { "/api": "http://127.0.0.1:8766" },
  },
});
