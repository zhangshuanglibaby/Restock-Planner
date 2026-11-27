// 第十步：开发时通过同源路径访问后端，不把会话带到跨站地址。
import { defineConfig } from 'vite' // Vite 提供有类型的代理配置。
import vue from '@vitejs/plugin-vue' // 编译 Vue 单文件组件。
export default defineConfig({ // 前端只使用本地开发代理。
  plugins: [vue()], // 支持 Vue 的模板和脚本。
  server: { // 页面始终通过本地固定端口访问。
    host: '127.0.0.1', // 与后端允许的来源主机保持一致。
    port: process.env.VITE_TEST_PORT === '0' ? 0 : 5173, // 日常固定端口；并行浏览器测试使用随机端口。
    strictPort: process.env.VITE_TEST_PORT !== '0', // 日常避免 Origin 意外变化；测试使用隔离端口。
    proxy: { '/api': { target: process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: false, headers: { host: '127.0.0.1:5173' } } }, // 代理目标可在联调时覆盖，Host 与页面 Origin 一致。
  }, // 结束开发服务器配置。
}) // 结束 Vite 配置。
