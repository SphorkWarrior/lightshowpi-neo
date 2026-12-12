import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',  // Listen on all network interfaces for remote access
    allowedHosts: ['lightshowpi.local', 'lightshowpi'],
    port: 3000,
    watch: {
      ignored: [
        '**/node_modules/**',
        '../music/**',
        '../data/**',
        '../logs/**',
        '../venv/**',
        '../config/**'
      ]
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true
      }
    }
  },
  build: {
    outDir: 'dist',
    sourcemap: false
  }
})
