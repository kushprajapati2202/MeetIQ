import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The FastAPI backend (backend/main.py) is pinned to port 3200. Keep this in
// sync with backend/main.py and the uvicorn --port in the README.
const backend = 'http://127.0.0.1:3200'

// https://vitejs.dev/config/
export default defineConfig(() => {
  return {
    plugins: [react()],
    server: {
      port: 5173,
      host: true,
      // Proxy API + media requests to the backend so the frontend can use
      // relative URLs and keep working when opened over a LAN IP.
      proxy: {
        // ws: Rio streams the microphone to the wake-word detector over a WebSocket.
        '/api': { target: backend, changeOrigin: true, ws: true },
        '/archive_meetings': { target: backend, changeOrigin: true },
        '/storage': { target: backend, changeOrigin: true }
      }
    }
  }
})
