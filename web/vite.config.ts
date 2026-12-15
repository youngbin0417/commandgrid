import { defineConfig } from 'vite';

/**
 * 웹은 서버가 서빙하는 정적 산출물이다. `base: './'`이므로 `/`든 하위 경로든 그대로 뜬다.
 * 개발 중에는 `npm run dev`로 Vite를 띄우고, 아래 프록시로 `cg match serve`(8080)와
 * `cg replay serve`(8081)를 붙인다.
 */
export default defineConfig({
  base: './',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: 'es2022',
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      '/healthz': 'http://127.0.0.1:8080',
      '/config': 'http://127.0.0.1:8080',
      '/matches': { target: 'http://127.0.0.1:8080', ws: true },
      '/replay': { target: 'http://127.0.0.1:8081', ws: true },
    },
  },
});
