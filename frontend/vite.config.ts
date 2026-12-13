import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const dirname = path.dirname(fileURLToPath(import.meta.url))

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      // Mirrors the "@/*" path in tsconfig.app.json — both need to agree,
      // TypeScript checks types with its version, Vite resolves imports
      // at build/dev time with this one.
      '@': path.resolve(dirname, './src'),
    },
  },
  server: {
    host: true,       // needed so Vite is reachable from outside the Docker container
    port: 5173,
    watch: {
      usePolling: true, // file-change detection is unreliable on some Docker+OS combos otherwise
    },
    // The API is called on the page's own origin, as in production (Vercel's
    // rewrite): a phone opening http://<lan-ip>:5173 would otherwise call
    // localhost:8000 on itself, and the backend's CORS list only knows localhost.
    proxy: {
      '/api/v1': process.env.API_PROXY_TARGET ?? 'http://localhost:8000',
    },
  },
})
