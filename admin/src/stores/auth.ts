// 第二步：Pinia 仅保存当前页面的身份快照；真实会话由服务端 cookie 决定。
import { defineStore } from 'pinia' // 建立跨布局与路由守卫共享的会话状态。
import { ref } from 'vue' // 用户和恢复标记均是响应式内存变量。
import { apiRequest, setCsrfToken, type ApiUser } from '../api/client' // 使用统一请求和仅内存 CSRF。
export const useAuthStore = defineStore('auth', () => { // 把会话动作放在单个 store 内。
  const user = ref<Omit<ApiUser, 'csrf_token'> | null>(null) // 页面不需要读取防伪令牌。
  const restored = ref(false) // 标记本次页面加载已向服务端核实身份。
  let pendingRestore: Promise<void> | null = null // 并发导航共享一次 me 请求。
  function clear(): void { // 退出或过期时同时清理身份与防伪值。
    user.value = null // 清除页面显示的账号。
    setCsrfToken(null) // 使后续写请求不复用失效令牌。
    restored.value = true // 后续守卫不重复发起失效恢复。
  } // 结束本地清理。
  function accept(data: ApiUser): void { // 登录和恢复共享同一状态更新。
    user.value = { id: data.id, username: data.username, role: data.role } // 只保留用于展示的身份字段。
    setCsrfToken(data.csrf_token) // 防伪值存入非持久化的请求层内存。
    restored.value = true // 服务端身份已核实。
  } // 结束接收身份。
  async function restore(recheck = false): Promise<void> { // 刷新和每次进入受保护路由时核实 HttpOnly cookie。
    if (restored.value && !recheck) return // 仅公开登录页可以复用当前身份快照。
    if (!pendingRestore) pendingRestore = (async () => { // 首次导航才发起 me 请求。
      try { // 401 表示匿名；网络故障则交给守卫的登录页重试。
        accept(await apiRequest<ApiUser>('/api/auth/me')) // 成功时同时恢复当前会话的 CSRF。
      } catch { // 不能凭旧内存数据绕过受保护路由。
        clear() // 失效和不可用时均不允许进入工作台。
      } // 结束身份恢复。
    })().finally(() => { pendingRestore = null }) // 完成后释放共享请求。
    await pendingRestore // 并发守卫等待相同结果。
  } // 结束恢复身份。
  async function login(username: string, password: string): Promise<void> { // 凭据仅作为本次请求参数。
    accept(await apiRequest<ApiUser>('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) })) // 登录后接收身份与防伪信息。
  } // 不持久化密码。
  async function logout(): Promise<void> { // 先在后端撤销 cookie 再清理前端。
    await apiRequest<{ logged_out: boolean }>('/api/auth/logout', { method: 'POST' }) // 请求层自动附带 CSRF 与同源 cookie。
    clear() // 后端成功撤销后清空页面身份。
  } // 结束退出。
  return { user, restored, clear, restore, login, logout } // 暴露守卫和界面需要的最小操作。
}) // 结束会话 store。
