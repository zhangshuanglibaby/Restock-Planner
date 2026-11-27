// 第三步：只开放本任务真正交付的工作台入口，后续业务页不伪造实现。
import { createRouter, createWebHistory } from 'vue-router' // 使用可刷新的真实 URL。
import { useAuthStore } from '../stores/auth' // 每次进入受保护区域核对服务端身份。
import LoginView from '../views/LoginView.vue' // 未登录用户的凭据入口。
import WorkspaceView from '../views/WorkspaceView.vue' // 当前批次 SKU 只读取服务端列表。
import SkuRiskView from '../views/SkuRiskView.vue' // 风险提示入口不实现后续复核功能。
import ImportsView from '../views/ImportsView.vue' // 四表预检、正式导入与历史切换。
import ReviewsView from '../views/ReviewsView.vue' // 跨批次查询已保存复核记录并导出真实 CSV。
import DocumentsView from '../views/DocumentsView.vue' // 业务资料的服务端版本、正文编辑及索引重建。
import AppLayout from '../components/AppLayout.vue' // 顶栏与基础导航只为受保护区域渲染。
export const router = createRouter({ // 配置浏览器历史模式与应用路径。
  history: createWebHistory(), // Vite 回退到 index.html 以支持刷新。
  routes: [ // 登录和已登录工作台为本任务实际交付的两个页面。
    { path: '/', redirect: '/workspace' }, // 根路径导向默认工作台。
    { path: '/login', name: 'login', component: LoginView }, // 登录页无需身份即可访问。
    { path: '/workspace', component: AppLayout, children: [ // 工作台共享业务布局。
      { path: '', name: 'workspace', component: WorkspaceView, meta: { requiresAuth: true } }, // 当前批次的真实 SKU 列表。
      { path: '/imports', name: 'imports', component: ImportsView, meta: { requiresAuth: true } }, // 上传、预检和历史切换共用认证布局。
      { path: '/reviews', name: 'reviews', component: ReviewsView, meta: { requiresAuth: true } }, // 查询跨批次的复核历史及导出结果。
      { path: '/documents', name: 'documents', component: DocumentsView, meta: { requiresAuth: true } }, // 服务端资料目录和全局索引状态。
      { path: '/documents/:documentId', name: 'document-detail', component: DocumentsView, meta: { requiresAuth: true } }, // 可刷新的单篇 Markdown 详情。
      { path: '/batches/:batchId/skus/:skuCode', name: 'sku-risk', component: SkuRiskView, meta: { requiresAuth: true } }, // 列表进入真实后端的风险提示，不实现复核。
    ] }, // 结束已登录布局。
  ], // 结束路由列表。
}) // 结束路由实例。
function safeTarget(value: unknown): string { // 防止登录后跳转到外站或登录循环。
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\') || value.split(/[?#]/, 1)[0] === '/login') return '/workspace' // 非站内目标回到工作台。
  return value // 保留有效的原路径和查询参数。
} // 结束原目标校验。
export function loginTarget(value: unknown): string { return safeTarget(value) } // 登录提交后复用同一跳转规则。
router.beforeEach(async (to) => { // 守卫在渲染页面前统一恢复会话。
  const auth = useAuthStore() // 从应用已安装的 Pinia 读取身份。
  await auth.restore(to.meta.requiresAuth === true) // 进入保护区时重新核实 cookie，刷新后也从 me 恢复。
  if (to.meta.requiresAuth && !auth.user) return { name: 'login', query: { redirect: to.fullPath } } // 匿名访问保留完整站内目标。
  if (to.name === 'login' && auth.user) return loginTarget(to.query.redirect) // 已登录访问登录页回到原目标。
}) // 结束前置守卫。
