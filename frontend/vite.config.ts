import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Two modes, one config.
//
//  start.bat : `vite build` -> dist/, which FastAPI serves. Everything is on :8000,
//              so /api is same-origin and the proxy below is never consulted.
//  dev.bat   : `vite dev` on :5173 with /api proxied to :8000 for hot reload.
//
// base MUST be absolute '/'.
//
// With base:'./' vite emits <script src="./assets/index-*.js">, which the browser
// resolves RELATIVE TO THE CURRENT ROUTE. At / that is /assets/... and works; at
// /snapshot/INE570L01029 it becomes /snapshot/assets/index-*.js, which the SPA
// fallback answered with index.html at content-type text/html -- so the module
// script never loaded, React never mounted, and any deep link or hard refresh
// rendered a blank page while returning HTTP 200. Absolute '/' resolves the same
// from every route depth.
export default defineConfig({
  plugins: [react()],
  base: '/',
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
