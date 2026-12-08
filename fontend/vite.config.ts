import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path' // 1. Thêm import này

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/chat': 'http://localhost:8000',
    },
  },
  optimizeDeps: {
    include: ['@react-three/fiber', '@react-three/drei'],
  },
  // 2. Thêm cấu hình resolve dưới đây
  resolve: {
    // Canvas and Drei hooks must share the same Fiber context.
    dedupe: ['@react-three/fiber'],
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
})
