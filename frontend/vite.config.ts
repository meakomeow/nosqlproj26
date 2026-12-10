import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // Docker Desktop on Windows doesn't pass file change events into containers, so poll there.
    watch: process.env.VITE_POLLING ? { usePolling: true } : undefined,
    // Forward /api/* to the FastAPI backend so the browser sees one origin.
    // In Docker the backend is reachable as http://backend:8000 (set by docker-compose.yml).
    proxy: {
      '/api': {
        target: process.env.API_URL ?? 'http://localhost:8000',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
