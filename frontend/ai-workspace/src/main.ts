import './assets/main.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'
// 说明：Element Plus 采用按需导入（见 vite.config.ts 的 AutoImport / Components）。
// 这里不再 import ElementPlus 与 'element-plus/dist/index.css'，
// 组件与 ElMessage 等 API 的样式会在实际使用处自动注入，避免首屏加载完整 UI 库 CSS。
import App from './App.vue'
import router from './router'
import { installObservability } from './utils/observability'

const app = createApp(App)

app.use(createPinia())
installObservability(app, router)
app.use(router)

app.mount('#app')
