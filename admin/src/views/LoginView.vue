<script setup lang="ts"> // 第四步：表单只做体验校验，凭据真假由后端判断。
import { ref } from 'vue' // 使用内存变量维护一次登录尝试。
import { useRoute, useRouter } from 'vue-router' // 登录后返回守卫保存的原路径。
import { ElButton, ElInput } from 'element-plus' // 按需使用主题已覆盖的表单控件。
import { Eye, Lock, User } from '@lucide/vue' // 输入框与密码显隐使用对应的图标。
import { ApiError } from '../api/client' // 区分凭据错误和连接错误。
import { loginTarget } from '../router' // 防止外部跳转与登录循环。
import { useAuthStore } from '../stores/auth' // 登录成功后更新内存身份。
import logoBanner from '../assets/images/logo-banner.png' // 左侧展示区插画。
const auth = useAuthStore() // 与路由守卫共享同一个 Pinia store。
const route = useRoute() // 读取被保护页面的原目标。
const router = useRouter() // 提交成功后切换路由。
const username = ref('') // 账号不写入持久化存储。
const password = ref('') // 密码仅在当前组件内存中存在。
const showPassword = ref(false) // 密码默认隐藏，允许手动切换可见性。
const busy = ref(false) // 避免连续点击造成重复登录。
const error = ref('') // 展示服务端错误或可重试的网络错误。
const accountError = ref('') // 账号为空时给出独立提示。
const passwordError = ref('') // 密码不足六位时给出独立提示。
async function submit(): Promise<void> { // 先校验再发送真实请求。
  if (busy.value) return // 连续触发提交事件也只处理一次。
  accountError.value = username.value.trim() ? '' : '请输入账号' // 空白账号不可提交。
  passwordError.value = password.value.length >= 6 ? '' : '密码至少 6 位' // 与产品要求一致。
  error.value = '' // 新尝试清理上次服务端反馈。
  if (accountError.value || passwordError.value) return // 校验失败不调用后端。
  busy.value = true // 请求期间禁用按钮和表单。
  try { // 成功后按守卫保存的站内路径返回。
    await auth.login(username.value.trim(), password.value) // 凭据仅发送给同源代理。
    password.value = '' // 登录后立即清除组件内存的明文密码。
    await router.replace(loginTarget(route.query.redirect)) // 保留原路由路径和 query。
  } catch (failure) { // 凭据错误统一提示，服务故障允许重试。
    if (failure instanceof ApiError && failure.status === 401) error.value = '账号或密码错误' // 不透露账号是否存在。
    else if (failure instanceof ApiError && failure.status === 429) error.value = '尝试过于频繁，请稍后重试' // 后端节流不能归为凭据错误。
    else error.value = '服务不可用，请稍后重试' // 网络、超时及其他故障统一可重试。
  } finally { // 无论结果如何恢复提交能力。
    busy.value = false // 请求完成后可再次操作。
  } // 结束请求处理。
} // 结束表单提交。
</script> <!-- 结束登录逻辑。 -->
<template> <!-- 第五步：明确标注每个输入和错误，键盘也能提交。 -->
  <main class="login-page"> <!-- 整屏两列，无页面级背景图。 -->
    <div class="login-box"> <!-- 左四成、右六成的全屏分栏。 -->
      <aside class="login-banner" aria-hidden="true"> <!-- 左侧渐变底，标题在插画上方。 -->
        <div class="login-banner-copy">
          <div class="login-brand">在售款补货决策工作台</div>
          <p>让补货决策更高效、更清晰、更可控</p>
        </div>
        <img class="login-banner-img" :src="logoBanner" alt="" />
      </aside>
      <section class="login-panel" aria-labelledby="login-title"> <!-- 右侧白底加底图，表单在列内居中。 -->
        <div class="login-panel-body">
        <h1 id="login-title">欢迎回来</h1> <!-- 保留登录页可访问的标题。 -->
        <p class="muted">登录后开启高效的补货决策流程</p>
        <form class="login-form" novalidate @submit.prevent="submit"> <!-- 原生表单支持回车提交。 -->
          <label class="login-label" for="username">账号</label> <!-- 隐藏视觉标签但保留输入关联。 -->
          <ElInput id="username" v-model="username" name="username" autocomplete="username" :disabled="busy" :aria-invalid="!!accountError" :aria-describedby="accountError ? 'account-error' : undefined" :class="{ 'has-error': !!accountError }" placeholder="请输入账号" @input="accountError = ''; error = ''">
            <template #prefix><User :size="20" aria-hidden="true" /></template>
          </ElInput>
          <span v-if="accountError" id="account-error" class="field-error" role="alert">{{ accountError }}</span>
          <label class="login-label" for="password">密码</label>
          <ElInput id="password" v-model="password" :type="showPassword ? 'text' : 'password'" name="password" autocomplete="current-password" :disabled="busy" :aria-invalid="!!passwordError" :aria-describedby="passwordError ? 'password-error' : undefined" :class="{ 'has-error': !!passwordError }" placeholder="请输入密码" @input="passwordError = ''; error = ''">
            <template #prefix><Lock :size="20" aria-hidden="true" /></template>
            <template #suffix>
              <button class="login-visibility" type="button" :disabled="busy" :aria-label="showPassword ? '隐藏密码' : '显示密码'" :aria-pressed="showPassword" @click="showPassword = !showPassword">
                <Eye v-if="!showPassword" :size="20" aria-hidden="true" />
                <User v-else :size="20" aria-hidden="true" />
              </button>
            </template>
          </ElInput>
          <span v-if="passwordError" id="password-error" class="field-error" role="alert">{{ passwordError }}</span>
          <p v-if="error" class="login-error" role="alert">{{ error }}</p> <!-- 凭据错误或可重试故障。 -->
          <ElButton type="primary" native-type="submit" :loading="busy" :disabled="busy" class="login-submit">{{ busy ? '登录中…' : '登录' }}</ElButton>
        </form>
        </div>
      </section>
    </div>
  </main> <!-- 结束独立页面。 -->
</template> <!-- 结束登录模板。 -->
