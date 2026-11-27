<script setup lang="ts"> // 第一步：按批次和 SKU 独立管理服务端会话与正在生成的临时预览。
import { computed, onMounted, onUnmounted, ref } from 'vue' // 卸载时中止网络并作废迟到结果。
import { AlertTriangle, Check, Clock, Info, LoaderCircle, RefreshCw, Sparkles, User } from '@lucide/vue' // 助手头图、进度与发送入口共用图标。
import { ApiError, apiPageRequest, streamChat, type ChatEvent } from '../api/client' // JSON 历史与 POST SSE 共享同源会话约定。
interface Citation { document_id: number; title: string; heading: string | null; position: number; text_version: number; index_version: number; content: string } // 引用只接收检索命中的真实片段。
interface Message { id: number; batch_id: number; sku_code: string; request_id: string; question: string; answer: string | null; references: Citation[]; status: 'generating' | 'completed' | 'failed' | 'interrupted'; created_at: string; finished_at: string | null } // 回看只认服务端持久状态。
interface ConversationPage { batch_id: number; sku_code: string; items: Message[] } // 每页的上下文也要核对。
interface QuestionTemplate { id: string; label: string; question: string } // 气泡展示短文案，发送仍用完整问题。
type StageKey = 'context' | 'policy' | 'generate' // 与服务端真实阶段一一对应。
interface ProgressStep { key: StageKey; label: string; state: 'pending' | 'active' | 'done' } // 进度条只反映真实推进。
interface Props {
  batchId: number
  skuCode: string
  hasRecommendation?: boolean // 兼容详情页传参；模板已统一为规则解释，不再分流。
}
const props = withDefaults(defineProps<Props>(), {
  hasRecommendation: true
}) // 保留 props 以兼容现有详情页调用。
const question = ref('') // 仅手动输入或失败回填时使用，模板点击不写入。
const messages = ref<Message[]>([]) // 刷新后从数据库分页读取，而不是浏览器缓存。
const total = ref(0) // 分页数取服务端 meta.total。
const page = ref(1) // 新消息出现后回到第一页。
const loading = ref(false) // 历史读取状态独立于业务证据。
const historyError = ref('') // 失败提供重试入口而不阻断复核。
const sending = ref(false) // 同一次会话不并发发送两条问题。
const liveQuestion = ref('') // 当前提问独立于历史正式记录。
const liveText = ref('') // 仅作为未完成预览，绝不写入历史回答。
const liveStatus = ref('') // 连接故障或模型失败必须明确说明。
const currentStage = ref<StageKey | ''>('') // 空表示尚未收到阶段事件，仍显示首步进行中。
const doneStages = ref<StageKey[]>([]) // 已完成阶段按到达顺序记录。
const policyHitCount = ref<number | null>(null) // 仅在 policy/generate 阶段展示真实命中篇数。
const pageSize = 20 // 与后端分页默认值一致。
const STAGE_ORDER: StageKey[] = ['context', 'policy', 'generate'] // 固定工作流顺序，不伪造跳步。
const templates: QuestionTemplate[] = [ // 统一做规则/名词解释，不绑定当前 SKU 数值。
  {
    id: 'calc',
    label: '参考补货量一般是按什么规则算出来的？',
    question: '参考补货量一般是按什么规则算出来的？'
  },
  {
    id: 'risk',
    label: '风险状态是什么含义？和覆盖天数、交期有什么关系？',
    question: '风险状态是什么含义？和覆盖天数、交期有什么关系？'
  },
  {
    id: 'lead-time',
    label: '交期到底管什么用？“到货前可能缺货”会不会把参考量改大？',
    question: '交期到底管什么用？“到货前可能缺货”会不会把参考量改大？'
  },
  {
    id: 'inventory',
    label: '缺库存行和库存为 0 有什么区别？缺销售记录会不会被当成 0？',
    question: '缺库存行和库存为 0 有什么区别？缺销售记录会不会被当成 0？'
  },
  {
    id: 'review',
    label: '确认、调整数量、需补数据分别什么时候用？AI 说的话会不会写进复核记录？',
    question: '确认、调整数量、需补数据分别什么时候用？AI 说的话会不会写进复核记录？'
  }
]
const progressSteps = computed((): ProgressStep[] => { // 把服务端阶段转成可读进度条；仅发送中展示。
  if (!sending.value) return []
  const finished = new Set(doneStages.value)
  const active = currentStage.value || 'context'
  return STAGE_ORDER.map((key) => {
    const hit = policyHitCount.value
    const labels: Record<StageKey, string> = {
      context: finished.has('context') ? '已确认当前会话' : '正在确认当前会话…',
      policy: finished.has('policy')
        ? (hit === null ? '已完成资料检索' : hit > 0 ? `已检索到 ${hit} 篇资料` : '资料检索完成，暂无命中')
        : '正在检索业务资料…',
      generate: active === 'generate' || liveText.value ? '正在生成解释…' : '等待生成解释…'
    }
    const state: ProgressStep['state'] = finished.has(key) ? 'done' : key === active ? 'active' : 'pending'
    return { key, label: labels[key], state }
  })
}) // 结束进度计算。
let active = true // 卸载后所有异步返回均无效。
let version = 0 // 当前流的代际只在新提问或离开时变化。
let historyVersion = 0 // 翻页和刷新只作废旧历史请求，不中断正在进行的流。
let controller: AbortController | null = null // 当前 POST 连接由本组件拥有。
const path = () => `/api/batches/${props.batchId}/skus/${encodeURIComponent(props.skuCode)}` // URL 永远显式绑定所选快照。
const statusName = (status: Message['status']): string => ({ generating: '生成中', completed: '已完成', failed: '失败', interrupted: '已中断' })[status] // 状态用中文文字而非仅靠颜色。
const time = (value: string): string => Number.isNaN(Date.parse(value)) ? value : new Date(value).toLocaleString('zh-CN') // 用户看到实际消息时间。
function plainAnswer(text: string): string { // 清洗标题/加粗等，保留编号要点换行以便分条阅读。
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.*?)\*\*/g, '$1')
    .replace(/__(.*?)__/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^>\s?/gm, '')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
function answerPoints(text: string): string[] { // 把回答拆成短要点；没有换行时整段作为一条。
  const plain = plainAnswer(text)
  if (!plain) return []
  const lines = plain
    .split(/\n+/)
    .map((line) => line.replace(/^\s*(?:\d+[.)、]|[·•])\s*/, '').trim())
    .filter(Boolean)
  return lines.length ? lines : [plain]
}
function validate(data: ConversationPage): boolean { return data.batch_id === props.batchId && data.sku_code === props.skuCode && Array.isArray(data.items) && data.items.every((item) => item.batch_id === props.batchId && item.sku_code === props.skuCode) } // 不展示错批次或错 SKU 的历史。
function resetLiveProgress(): void { // 新提问或结束时清空进度，避免串轮。
  currentStage.value = ''
  doneStages.value = []
  policyHitCount.value = null
}
async function fetchPage(number: number, stamp: number): Promise<{ items: Message[]; total: number }> { // 翻页和状态对账使用同一认证客户端。
  const result = await apiPageRequest<ConversationPage>(`${path()}/conversations?page=${number}&page_size=${pageSize}`) // 服务端返回最新消息优先。
  if (!validate(result.data)) throw new ApiError(200, 'INVALID_RESPONSE', '对话记录与当前 SKU 不一致，请重试', null) // 归属校验失败不渲染旧事实。
  if (!active || stamp !== historyVersion) throw new Error('STALE_CONTEXT') // 旧历史请求不能改变新页状态。
  return { items: result.data.items, total: result.total } // 只返回同一个复合键的数据。
} // 结束历史页读取。
async function loadHistory(number = page.value): Promise<void> { // 用户首次进入、翻页和手动重试都从服务器读取。
  const stamp = ++historyVersion // 并行历史请求只允许最新一轮写回。
  loading.value = true // 页面明确等待真实历史。
  historyError.value = '' // 新请求清除上一次故障。
  try { const result = await fetchPage(number, stamp); if (!active || stamp !== historyVersion) return; messages.value = result.items; total.value = result.total; page.value = number } // 成功后替换整页，不混入其他会话。
  catch (cause) { if (active && stamp === historyVersion) { messages.value = []; total.value = 0; historyError.value = cause instanceof ApiError ? cause.message : '对话历史读取失败，请重试' } } // 网络故障不展示陈旧记录。
  finally { if (active && stamp === historyVersion) loading.value = false } // 旧请求不解锁新请求。
} // 结束分页加载。
async function reconcile(requestId: string, stamp: number, fillInputOnFailure: boolean, text: string): Promise<void> { // done 后持久写入可能略晚于 SSE；失败消息不会进入历史。
  const historyStamp = ++historyVersion // 对账优先于在途翻页响应，流代际仍独立。
  for (let attempt = 0; attempt < 8 && active && stamp === version; attempt += 1) { // 有界重读防止无限轮询。
    try { // 成功消息可能落在任何页，按服务端 total 搜索。
      const first = await fetchPage(1, historyStamp) // 每次先刷新首页以呈现最新记录。
      let found = first.items.find((item) => item.request_id === requestId && item.status === 'completed') // 历史只保留已完成回答。
      for (let number = 2; !found && number <= Math.ceil(first.total / pageSize) && active && stamp === version; number += 1) {
        const next = await fetchPage(number, historyStamp)
        found = next.items.find((item) => item.request_id === requestId && item.status === 'completed')
      }
      if (!active || stamp !== version || historyStamp !== historyVersion) return // 离开旧 SKU 或另起翻页后不更新状态。
      if (found) {
        messages.value = first.items
        total.value = first.total
        page.value = 1
        liveText.value = ''
        resetLiveProgress()
        question.value = ''
        liveQuestion.value = ''
        liveStatus.value = ''
        return
      }
      // 失败/中断不会写入历史；若 SSE 已给出错误，刷新历史后结束对账。
      if (liveStatus.value) {
        messages.value = first.items
        total.value = first.total
        page.value = 1
        liveText.value = ''
        resetLiveProgress()
        if (fillInputOnFailure) question.value = text
        return
      }
    } catch (cause) { if (active && stamp === version) historyError.value = cause instanceof ApiError ? cause.message : '对话状态读取失败，请重试' } // 对账失败不假定完成。
    await new Promise((resolve) => setTimeout(resolve, 250)) // 给服务端提交最终状态留出短暂时间。
  } // 结束有界状态查询。
  if (active && stamp === version && historyStamp === historyVersion) {
    liveText.value = ''
    resetLiveProgress()
    if (!liveStatus.value) liveStatus.value = '本次未形成正式回答，可重试；失败记录不会写入历史。'
    if (fillInputOnFailure) question.value = text
    await loadHistory(1)
  } // 超时仍刷新最新服务端状态，但不提升半段内容为答案。
} // 结束服务端状态对账。
function accept(event: ChatEvent): void { // SSE 数据只用于实时预览，最终仍以持久消息为准。
  if (!active) return // 卸载后拒绝迟到回调。
  if (event.type === 'stage' && typeof event.data.name === 'string') {
    const name = event.data.name as StageKey
    if (!STAGE_ORDER.includes(name)) return // 忽略未知阶段，避免假进度。
    if (typeof event.data.count === 'number' && Number.isFinite(event.data.count)) {
      policyHitCount.value = Math.max(0, Math.trunc(event.data.count)) // 篇数只取服务端真实值。
    }
    if (name === 'generate') {
      if (!doneStages.value.includes('policy')) doneStages.value = [...doneStages.value, 'policy']
      currentStage.value = 'generate'
      return
    }
    if (!doneStages.value.includes(name)) doneStages.value = [...doneStages.value, name]
    const index = STAGE_ORDER.indexOf(name)
    currentStage.value = index >= 0 && index < STAGE_ORDER.length - 1 ? STAGE_ORDER[index + 1] : name
  }
  if (event.type === 'delta' && typeof event.data.text === 'string') {
    currentStage.value = 'generate'
    liveText.value += event.data.text // 逐块追加而非替换文本。
  }
  if (event.type === 'error') {
    liveText.value = ''
    resetLiveProgress()
    liveStatus.value = typeof event.data.message === 'string' ? `失败：${event.data.message}` : '模型失败，请重试'
  }
} // 结束事件接收。
async function send(override?: string, options: { fillInputOnFailure?: boolean } = {}): Promise<void> { // 模板点击与表单提交共用同一发送入口。
  const fromTemplate = override !== undefined // 模板路径绝不写入文本域。
  const text = (override ?? question.value).trim() // 空白问题不发送。
  if (!text || sending.value) return // 防双击与空请求。
  if (text.length > 2000) { liveStatus.value = '问题不能超过 2000 字'; return } // 与服务端长度限制一致。
  const fillInputOnFailure = options.fillInputOnFailure ?? !fromTemplate // 模板默认失败也不强行占输入框；表单失败保留原文。
  const stamp = ++version // 新提问单独开启流代际，不中断正在读取的历史。
  controller = new AbortController() // 路由离开可取消正在进行的流。
  sending.value = true // 持续到服务端终态对账结束。
  liveQuestion.value = text // 回答生成期间始终显示本轮问题。
  liveText.value = ''
  liveStatus.value = ''
  resetLiveProgress()
  currentStage.value = 'context' // 一点击就进入首步，避免长时间静止。
  let requestId = '' // 通过事件或 HTTP 异常找到服务端持久消息。
  let done = false // 未收到 done 的任何文本都不完整。
  try { // POST 使用同源 cookie 和内存 CSRF。
    await streamChat(`${path()}/chat/stream`, text, controller.signal, (event) => {
      if (!active || stamp !== version) return
      requestId = event.requestId
      accept(event)
      if (event.type === 'done') done = true
    })
    if (active && stamp === version && !done && !liveStatus.value) liveStatus.value = '连接中断，回答未完成，请重试'
  } catch (cause) { // HTTP、模型和意外断线都不能成为完成的回答。
    if (active && stamp === version) {
      if (cause instanceof ApiError) requestId ||= cause.requestId ?? ''
      if (!liveStatus.value) liveStatus.value = cause instanceof ApiError ? cause.message : '连接中断，回答未完成，请重试'
      liveText.value = ''
      resetLiveProgress()
      if (fillInputOnFailure) question.value = text
    }
  } finally { // 收尾时读取持久状态，不依赖流里的半段回答。
    if (active && stamp === version) {
      if (requestId) await reconcile(requestId, stamp, fillInputOnFailure, text)
      else await loadHistory(1)
      if (active) {
        sending.value = false
        controller = null
      }
    }
  }
} // 结束发送逻辑。
function askTemplate(template: QuestionTemplate): void { // 一点模板即发送，不填充文本域。
  void send(template.question, { fillInputOnFailure: false })
}
onMounted(() => { void loadHistory(1) }) // 进入页面即按当前批次与 SKU 读取分页历史。
onUnmounted(() => { active = false; version += 1; historyVersion += 1; controller?.abort() }) // 切换路由或卸载立即断开流并丢弃迟到事件。
</script> <!-- 结束按上下文隔离的助手逻辑。 -->
<template> <!-- 头与输入固定，中间历史滚动，避免侧栏被对话撑到无限长。 -->
  <aside class="decision-ai" aria-label="AI 助手">
    <header class="ai-head">
      <span class="ai-head-icon" aria-hidden="true"><Sparkles :size="16" :stroke-width="2" /></span>
      <div class="ai-head-copy">
        <h2>AI 助手</h2>
        <p>规则与名词解释 · 按批次与 SKU 隔离会话</p>
      </div>
    </header>
    <div class="ai-body">
      <details class="ai-recommend" open>
        <summary class="ai-recommend-title">为你推荐</summary>
        <ul class="ai-recommend-list">
          <li v-for="template in templates" :key="template.id">
            <button
              type="button"
              class="ai-recommend-item"
              :disabled="sending"
              :title="template.question"
              @click="askTemplate(template)"
            >
              {{ template.label }}
            </button>
          </li>
        </ul>
      </details>
      <div class="ai-scroll">
        <div class="ai-history-head">
          <h3>问答历史</h3>
          <span>仅展示本 SKU</span>
        </div>
        <p v-if="loading" class="ai-status" role="status">正在读取对话历史…</p>
        <p v-if="historyError" class="ai-status ai-status--error" role="alert">
          {{ historyError }}
          <button type="button" class="ai-retry" @click="loadHistory(1)">
            <RefreshCw :size="12" aria-hidden="true" />刷新历史
          </button>
        </p>
        <p v-if="!loading && !historyError && !messages.length && !liveQuestion" class="ai-status">暂无问答记录。</p>
        <ol v-if="messages.length" class="ai-messages">
          <li
            v-for="message in messages"
            :key="message.id"
            :class="['ai-message', `ai-message--${message.status}`]"
          >
            <div class="ai-question">
              <User :size="13" aria-hidden="true" />
              <strong>{{ message.question }}</strong>
            </div>
            <div class="ai-meta">
              <span class="ai-meta-time"><Clock :size="11" aria-hidden="true" />{{ time(message.created_at) }}</span>
              <span :class="['ai-status-tag', `ai-status-tag--${message.status}`]">
                <AlertTriangle v-if="message.status === 'failed' || message.status === 'interrupted'" :size="11" aria-hidden="true" />
                {{ statusName(message.status) }}
              </span>
            </div>
            <div class="ai-message-body">
              <ol v-if="message.status === 'completed'" class="ai-answer-list">
                <li v-for="(point, index) in answerPoints(message.answer ?? '')" :key="`${message.id}-${index}`">
                  {{ point }}
                </li>
              </ol>
              <p v-else class="ai-status">正在生成，尚无正式回答。</p>
            </div>
          </li>
        </ol>
        <nav v-if="total > pageSize" class="ai-pages" aria-label="对话分页">
          <button type="button" :disabled="page <= 1 || loading" @click="loadHistory(page - 1)">上一页</button>
          <span>第 {{ page }} / {{ Math.ceil(total / pageSize) }} 页</span>
          <button type="button" :disabled="page * pageSize >= total || loading" @click="loadHistory(page + 1)">下一页</button>
        </nav>
        <section v-if="liveQuestion" class="ai-live" aria-live="polite">
          <div class="ai-question">
            <User :size="13" aria-hidden="true" />
            <strong>{{ liveQuestion }}</strong>
          </div>
          <ol v-if="sending && progressSteps.length" class="ai-progress" aria-label="回答进度">
            <li
              v-for="step in progressSteps"
              :key="step.key"
              :class="['ai-progress-step', `ai-progress-step--${step.state}`]"
            >
              <span class="ai-progress-mark" aria-hidden="true">
                <Check v-if="step.state === 'done'" :size="11" />
                <LoaderCircle v-else-if="step.state === 'active'" :size="11" class="ai-spin" />
                <span v-else class="ai-progress-dot"></span>
              </span>
              <span>{{ step.label }}</span>
            </li>
          </ol>
          <div v-if="liveText && sending" class="ai-live-draft">
            <p class="ai-status">生成中：</p>
            <ol class="ai-answer-list">
              <li v-for="(point, index) in answerPoints(liveText)" :key="`live-${index}`">{{ point }}</li>
            </ol>
          </div>
          <p v-if="liveStatus" class="ai-status ai-status--error" role="alert">
            {{ liveStatus }}
            <button
              v-if="!sending && liveQuestion"
              type="button"
              class="ai-retry"
              @click="send(liveQuestion, { fillInputOnFailure: false })"
            >
              <RefreshCw :size="12" aria-hidden="true" />重试
            </button>
          </p>
        </section>
      </div>
      <div class="ai-composer">
        <form class="ai-form" @submit.prevent="send()">
          <label for="ai-question">继续追问</label>
          <textarea
            id="ai-question"
            v-model="question"
            rows="2"
            maxlength="2000"
            :disabled="sending"
            placeholder="也可自行输入问题…"
          ></textarea>
          <button type="submit" class="ai-submit" :disabled="sending || !question.trim()">
            <Sparkles :size="14" aria-hidden="true" />
            {{ sending ? '正在回答…' : '发送问题' }}
          </button>
        </form>
        <p class="ai-footnote">
          <Info :size="12" aria-hidden="true" />
          AI 回答仅供参考，不构成正式建议或复核记录；建议以服务端证据为准。
        </p>
      </div>
    </div>
  </aside>
</template>
