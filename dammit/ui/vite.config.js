import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// Ports are offset from FUK's (3000 / 8000) so both apps can run side by side.
const BACKEND = `http://127.0.0.1:${process.env.DAMMIT_PORT || 8001}`

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 3001,
    // Loopback only; `./start.sh --lan` passes --host to open it up.
    host: '127.0.0.1',
    proxy: {
      '/api': { target: BACKEND, changeOrigin: true, xfwd: true },
    },
  },
})
