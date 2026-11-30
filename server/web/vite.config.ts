/// <reference types="node" />
/// <reference types="vitest/config" />
import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig, type ProxyOptions } from 'vite'

/** dev 代理目标可被环境变量覆盖；默认指向本机后端，避免开发环境误连生产。 */
const proxyTarget = process.env.WEB_PROXY_TARGET ?? 'http://127.0.0.1:8000'

/**
 * 相对 base 使产物在任意挂载路径下可用（根路径或子路径），部署位置变化零配置。
 * dev 代理指向本机后端：会话 Cookie 与 WebSocket 升级都经它转发。
 */
export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    proxy: {
      '/api': proxyEntry(),
      '/ota': proxyEntry(),
      '/gateway': proxyEntry(),
      // 语音素材的播放与预下载走这条前缀（服务端静态直出，不经 /api）
      '/voice': proxyEntry(),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  test: {
    environment: 'jsdom',
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,vue}'],
      exclude: ['src/**/*.test.ts', 'src/api/schema.d.ts'],
      reporter: ['text-summary'],
      thresholds: {
        statements: 36,
        branches: 29,
        functions: 25,
        lines: 38,
      },
    },
  },
})

/**
 * WS 隧道上的 ECONNRESET 是对端或链路的正常抖动；不接住它 node 进程会以
 * 未处理异常退出，整个 dev server 随之死掉。
 */
function proxyEntry(): ProxyOptions {
  return {
    target: proxyTarget,
    changeOrigin: true,
    ws: true,
    configure(proxy) {
      proxy.on('error', () => {})
    },
  }
}
