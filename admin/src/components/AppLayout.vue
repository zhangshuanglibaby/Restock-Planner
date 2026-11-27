<script setup lang="ts"> // 第六步：登录后布局只展示当前任务已实现的入口。
import { ref, onMounted } from 'vue' // 退出期间禁用重复请求，并在布局挂载后加载批次。
import { useRouter } from 'vue-router' // 退出后返回登录页。
import { LayoutDashboard, LogOut, Upload, ClipboardList, BookOpen } from '@lucide/vue' // 工作台、导入、复核与资料共用 Vue 图标。
import { useBatchStore } from '../stores/batches' // 退出时清理批次，并在进入保护区时恢复批次。
import { useAuthStore } from '../stores/auth' // 读取当前账号并执行后端退出。
const auth = useAuthStore() // 当前身份在 Pinia 内存中维护。
const batches = useBatchStore() // 批次状态供页面读取，退出时清理。
const router = useRouter() // 服务端撤销后跳转登录。
const leaving = ref(false) // 阻止退出按钮重复点击。
const error = ref('') // 网络失败时保留明确可重试提示。
onMounted(() => { void batches.load().catch(() => { /* 页面自行展示批次查询失败及重试入口。 */ }) }) // 登录后恢复供业务页面使用的批次状态。
async function logout(): Promise<void> { // 必须先等待后端撤销 cookie。
  if (leaving.value) return // 避免并发退出。
  leaving.value = true // 按钮进入提交状态。
  error.value = '' // 新尝试清除旧错误。
  try { // 成功退出后不再展示受保护内容。
    await auth.logout() // 受保护写请求自动附带 CSRF。
    batches.clear() // 避免退出后残留上一会话的历史快照。
    await router.replace('/login') // 返回未登录入口。
  } catch { // 后端不可达时不能假装会话已经撤销。
    error.value = '退出失败，请稍后重试' // 允许再次点击退出。
  } finally { // 无论退出结果都恢复按钮。
    leaving.value = false // 解除按钮禁用状态。
  } // 结束退出流程。
} // 结束退出操作。
</script> <!-- 结束布局行为。 -->
<template> <!-- 左侧通高导航与右侧顶栏、内容组成业务布局。 -->
  <div class="app-shell"> <!-- 保护区的外层排版。 -->
    <nav class="app-nav" aria-label="工作台导航"> <!-- 从页面顶部延伸到底部。 -->
      <router-link to="/workspace" class="app-nav-link"><LayoutDashboard :size="24" aria-hidden="true" />补货工作台</router-link> <!-- 当前批次的 SKU 入口。 -->
      <router-link to="/imports" class="app-nav-link"><Upload :size="24" aria-hidden="true" />数据导入</router-link> <!-- 单工作簿上传及历史批次入口。 -->
      <router-link to="/reviews" class="app-nav-link"><ClipboardList :size="24" aria-hidden="true" />复核记录</router-link> <!-- 浏览服务端已保存的复核结果与 CSV 导出。 -->
      <router-link to="/documents" class="app-nav-link"><BookOpen :size="24" aria-hidden="true" />业务资料</router-link> <!-- 编辑 Markdown 后由维护者手动触发索引重建。 -->
      <button type="button" class="app-nav-link app-nav-logout" :disabled="leaving" aria-label="退出登录" @click="logout"><LogOut :size="24" aria-hidden="true" /><span>退出</span></button> <!-- 退出固定在侧栏底部，失败后仍可重试。 -->
    </nav> <!-- 结束导航。 -->
    <div class="app-body"> <!-- 右侧顶栏与业务内容纵向排列。 -->
      <header class="app-header"> <!-- 从导航栏右侧开始。 -->
        <strong class="app-brand">在售款补货决策工作台</strong> <!-- 项目名称不暗示未实现数据能力。 -->
        <span class="app-account">账号：{{ auth.user?.username }}</span> <!-- 显示服务端身份。 -->
      </header> <!-- 结束页面顶栏。 -->
      <main class="app-content"> <!-- 业务页面插入点。 -->
        <p v-if="error" class="login-error" role="alert">{{ error }}</p> <!-- 退出失败保持可操作。 -->
        <router-view /> <!-- 当前只承载受保护落点。 -->
      </main> <!-- 结束主要内容。 -->
    </div> <!-- 结束右侧区域。 -->
  </div> <!-- 结束应用外壳。 -->
</template> <!-- 结束布局模板。 -->
