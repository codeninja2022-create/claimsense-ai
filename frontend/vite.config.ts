import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
  },
  server: {
    host: "localhost",   // Entra only accepts http://localhost:5173 (not 127.0.0.1) as the SPA redirect URI
    port: 5173,
    strictPort: true,    // a different port would not match the registered redirect URI
  },
});
