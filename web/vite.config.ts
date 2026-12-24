import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Nook serves dist/ itself, under /static/. Its security policy allows files
// from Nook only, so nothing is embedded in the page (assetsInlineLimit).
export default defineConfig({
  plugins: [react()],
  base: '/static/',
  build: { assetsInlineLimit: 0, target: 'es2022', chunkSizeWarningLimit: 900 },
})
