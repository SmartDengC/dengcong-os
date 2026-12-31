import { resolve } from "path";
import vue from "@vitejs/plugin-vue";
import UnoCSS from "unocss/vite";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const port = Number(env.VITE_PORT || 5173);
  const proxyTarget = env.VITE_PROXY_TARGET || "http://127.0.0.1:8765";

  return {
    base: "/static/pymold/",
    plugins: [vue(), UnoCSS()],
    resolve: {
      alias: {
        "@": resolve(__dirname, "src"),
      },
    },
    server: {
      port,
      host: "127.0.0.1",
      proxy: {
        "^/api/": {
          target: proxyTarget,
          changeOrigin: false,
        },
        "^/health/": {
          target: proxyTarget,
          changeOrigin: false,
        },
      },
    },
    build: {
      outDir: resolve(__dirname, "../app/web/static/pymold"),
      emptyOutDir: true,
      minify: "esbuild",
      rollupOptions: {
        output: {
          manualChunks: {
            "vue-vendor": ["vue"],
            "element-icons": ["@element-plus/icons-vue"],
            "element-plus": ["element-plus"],
          },
        },
      },
    },
  };
});
