import { fileURLToPath, URL } from 'node:url'

import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import vueJsx from '@vitejs/plugin-vue-jsx'
// import vueDevTools from 'vite-plugin-vue-devtools'
import tailwindcss from '@tailwindcss/vite'
// import path from 'node:path'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // 是否为生产构建：`vite build` 默认以 mode='production' 运行
  const isProd = mode === 'production'

  return {
    plugins: [
      vue(),
      vueJsx(),
      tailwindcss(),
      // ============================================================
      // Element Plus 按需导入
      // ------------------------------------------------------------
      // 不再在 main.ts 中 `app.use(ElementPlus)` + 引入完整 dist/index.css。
      // 两个插件分工：
      //   - AutoImport：处理 ElMessage / ElMessageBox 这类“函数式 API”，
      //     使用处无需手写 import，并自动带上对应组件样式；
      //   - Components：处理模板中的 <el-table> / <el-dropdown> 等组件标签，
      //     编译期替换为按需 import，并注入该组件的 CSS。
      // dts 放在 src 下，确保 tsconfig.app.json 的 include 能覆盖到，
      // 这样 vue-tsc 才能识别自动导入的标识符与全局组件类型。
      // ============================================================
      AutoImport({
        resolvers: [ElementPlusResolver()],
        dts: 'src/auto-imports.d.ts',
      }),
      Components({
        resolvers: [ElementPlusResolver()],
        dts: 'src/components.d.ts',
      }),
      // // 开发态 Vue DevTools，生产构建自动跳过
      // vueDevTools(),
    ],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    test: {
      environment: 'jsdom',
    },
    server: {
      // dev 环境：把 /api 开头的请求代理到后端，避免跨域
      host: '0.0.0.0',
      port: 5173,
      open: true,
      proxy: {
        '/api': {
          target: env.VITE_APP_API_BASE_URL,
          changeOrigin: true,
          rewrite: (p) => p.replace(/^\/api/, ''),
        },
      },
    },
    // css 配置
    // css: {
    //   preprocessorOptions: {
    //     scss: {
    //       additionalData: `@use "@/styles/variables.scss" as *;`
    //     }
    //   }
    // }

    // ============================================================
    // 生产构建优化配置
    // ============================================================
    build: {
      // 产物输出目录（默认 dist）
      outDir: 'dist',

      // 构建前是否清空输出目录（默认 true，避免残留旧的构建产物）
      emptyOutDir: true,

      // 目标浏览器语法：es2015+ 可减小产物体积（无需兼容老旧浏览器时保持默认即可）。
      // 更激进可设为 'esnext'，体积更小但兼容性下降。
      target: 'es2015',

      // 代码压缩器：'oxc' 是 Vite 8 默认（基于 Rust 的 oxc 压缩器，速度与压缩率俱佳）。
      // 备选：'terser' 压缩率略高但更慢；'esbuild' 需额外安装 esbuild 依赖。
      minify: 'oxc',

      // CSS 压缩方式：'lightningcss' 是 Vite 8 默认（基于 Rust，性能优于 esbuild）
      cssMinify: 'lightningcss',

      // CSS 是否单独拆分 chunk（默认 true，便于浏览器并行加载与按需加载）
      cssCodeSplit: true,

      // 小于该字节数的资源会被内联为 base64，减少 HTTP 请求次数（默认 4096 = 4kb）
      assetsInlineLimit: 4096,

      // 构建结束后是否打印 gzip 压缩后的体积（默认 true，便于观察产物大小）
      reportCompressedSize: true,

      // 单个 chunk 超过该体积(kb)时告警，用于提醒你检查分包是否合理（可按需调整）
      chunkSizeWarningLimit: 1000,

      // sourcemap 生成策略：
      //   false     不生成（默认，体积最小，推荐生产使用）
      //   'hidden'  生成 .map 但不被产物引用，便于线上定位问题且不暴露源码
      //   true      生成并在产物里引用（会暴露源码，谨慎用于生产）
      //   'inline'  内联进产物（体积大幅增加）
      sourcemap: false,

      // Rolldown 打包细节（Vite 8 底层用 Rolldown 取代 Rollup，故用 rolldownOptions）
      rolldownOptions: {
        output: {
          // ---- 代码分割（分包）----
          // 将体积大、更新频率低的第三方库拆成独立 chunk，收益：
          //   1. 充分利用浏览器对多文件的并行下载能力，加快首屏
          //   2. 第三方库内容不变时产物 hash 不变，命中浏览器强缓存，二次访问更快
          codeSplitting: {
            // 不递归捕获依赖：避免 element-plus 等库把共享的 vue 重复打进自己的 chunk
            includeDependenciesRecursively: false,
            // priority 越大越优先匹配；具体库优先，vendor 兜底捕获其余依赖
            groups: [
              // Markdown 只在聊天消息渲染时使用，单独分包避免进入首屏 vendor。
              {
                name: 'markdown',
                test: /node_modules[\\/](markdown-it|linkify-it|mdurl|punycode\.js|uc\.micro|entities)[\\/]/,
                priority: 40,
              },
              // Vue 全家桶：框架 + 路由 + 状态管理
              {
                name: 'vue-vendor',
                test: /node_modules[\\/](vue|vue-router|pinia|@vue)[\\/]/,
                priority: 30,
              },
              // element-plus 及底层定位/浮层依赖，UI 库体积大单独拆出
              {
                name: 'element-plus',
                test: /node_modules[\\/](element-plus|@element-plus|@popperjs|@floating-ui)[\\/]/,
                priority: 30,
              },
              // echarts + 渲染引擎 zrender，图表库体积大单独拆出
              {
                name: 'echarts',
                test: /node_modules[\\/](echarts|zrender)[\\/]/,
                priority: 30,
              },
              // 其余第三方库（axios、lucide-vue-next 等）统一归入 vendor
              { name: 'vendor', test: /node_modules/, priority: 10 },
            ],
          },

          // 产物文件命名：content hash 保证内容变化时文件名变化，实现缓存失效
          entryFileNames: 'assets/js/[name]-[hash].js',
          chunkFileNames: 'assets/js/[name]-[hash].js',
          assetFileNames: 'assets/[ext]/[name]-[hash][extname]',

          // oxc 压缩器精细控制：生产移除 console / debugger，减小体积并避免日志泄露。
          // 注意：会一并移除 console.warn / console.error，若线上排查需要日志请删掉 dropConsole。
          minify: {
            compress: { dropDebugger: isProd },
            mangle: true,
            codegen: true,
          },
        },
      },
    },
  }
})
