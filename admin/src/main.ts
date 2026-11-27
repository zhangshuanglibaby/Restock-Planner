// 第八步：先安装状态，再安装守卫，让首屏导航可以读取 Pinia。
import { createApp } from 'vue' // 创建正式应用入口。
import { createPinia } from 'pinia' // 持有刷新后重建的内存状态。
import { onUnauthorized } from './api/client' // 接收统一请求层的会话失效通知。
import { router } from './router' // 应用内的登录和受保护路径。
import { useAuthStore } from './stores/auth' // 失效时清除身份与 CSRF。
import { useBatchStore } from './stores/batches' // 会话过期时一同清除当前业务快照。
import 'element-plus/theme-chalk/base.css' // 先加载组件库基础样式。
import 'element-plus/theme-chalk/el-button.css' // 加载实际使用的按钮样式。
import 'element-plus/theme-chalk/el-input.css' // 加载实际使用的输入控件样式。
import './styles/theme.css' // 继承任务 00 的共享变量与控件覆盖。
import './styles/app.css' // 最后加载登录和布局的语义样式。
import App from './App.vue' // 路由视图作为应用根组件。
const app = createApp(App) // 建立 Vue 组件树。
const pinia = createPinia() // 建立独立的会话状态容器。
app.use(pinia) // 守卫运行前先注入 Pinia。
onUnauthorized(() => { // 统一处理非登录接口的 401。
  const auth = useAuthStore(pinia) // 判断失效前是否曾登录。
  const wasLoggedIn = !!auth.user // 首屏匿名 me 的 401 交由导航守卫处理。
  auth.clear() // 立即清除身份和内存中的 CSRF。
  useBatchStore(pinia).clear() // 防止未登录时内存中继续保留旧批次和 SKU 上下文。
  if (wasLoggedIn && router.currentRoute.value.name !== 'login') void router.replace({ name: 'login', query: { redirect: router.currentRoute.value.fullPath } }) // 已登录会话过期时保留原目标。
}) // 结束会话失效回调。
app.use(router) // 挂载路由并执行首次身份恢复。
app.mount('#app') // 在静态 HTML 的挂载点渲染实际页面。
