import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// VITE_API_PROXY 指向控制面地址；开发服务器把 /v1 与 /openapi.json 代理过去，保证同源 Cookie。
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  // 启动器会把最终解析出的控制面地址写入进程环境，优先于 .env.local 里的固定值
  const target = process.env.VITE_API_PROXY || env.VITE_API_PROXY || "http://127.0.0.1:8080";
  return {
    plugins: [react()],
    // Monaco 在打开预览时才被引用：预先告知开发服务器，避免运行到一半才发现新依赖而重新预构建、刷新页面
    optimizeDeps: { include: ["monaco-editor/editor/editor.api.js"] },
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: true,
      proxy: {
        "/v1": { target, changeOrigin: false },
        "/openapi.json": { target, changeOrigin: false },
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            react: ["react", "react-dom", "react-router-dom"],
            vendor: ["@tanstack/react-query", "@tanstack/react-virtual", "zustand", "dayjs"],
            antd: ["antd", "@ant-design/icons"],
            charts: ["echarts", "echarts-for-react"],
            markdown: ["react-markdown", "remark-gfm", "dompurify"],
          },
        },
      },
    },
  };
});
