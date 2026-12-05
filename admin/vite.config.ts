import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// One origin, as in production: this dev server forwards the API and sign-in to the admin's own Django process.
const backend = process.env.VITE_DEV_API ?? 'http://127.0.0.1:8011'
// changeOrigin off: Django compares the browser's Origin with Host, so Host must stay the page's own.
const forwarded = { target: backend, changeOrigin: false }

export default defineConfig({
  plugins: [react()],
  server: { port: 5181, strictPort: true, proxy: { '/admin-api': forwarded, '/auth': forwarded, '/healthz': forwarded } },
  build: { target: 'es2022' },
  test: { environment: 'jsdom', globals: true, setupFiles: ['./src/setup.ts'], include: ['src/**/*.test.{ts,tsx}'] },
})
