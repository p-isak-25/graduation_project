import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react-swc'

// https://vitejs.dev/config/
export default defineConfig({
  server: {
    host: '0.0.0.0',
    port: 3000,
    allowedHosts: ['epoch-pulse.wzero.dev'],
    proxy: {
      '/api': {
        target: 'http://epoch-pulse-realtime-gateway:8000',
        changeOrigin: true,
      },
      '/socket.io': {
        target: 'http://epoch-pulse-realtime-gateway:8000',
        changeOrigin: true,
        ws: true,
      },
    },
  },
  plugins: [react()],
})
