import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [tailwindcss()],
  esbuild: { jsx: "automatic" },
  build: { rollupOptions: { output: { manualChunks: { react: ["react", "react-dom"] } } } },
  server: {
    // `npm run dev` talks to the FastAPI server started on port 8766.
    proxy: { "/api": "http://127.0.0.1:8766" },
  },
});
