<script setup lang="ts"> // 第一步：详情仅消费服务端同一决策结果，不在浏览器重算建议或风险。
import { computed, onMounted, onUnmounted, ref, watch } from 'vue' // 请求代际和批次变化共同保护历史快照。
import { RouterLink, useRoute, useRouter } from 'vue-router' // 显式 URL 承载批次与 SKU。
import { Calendar, Clock, Database } from '@lucide/vue' // 头部快照事实与工作台批次卡片共用图标。
import { useBatchStore } from '../stores/batches' // 批次切换后退出旧详情。
import { ApiError, apiRequest } from '../api/client' // 保留 404 与网络故障的真实反馈。
import AiAssistant from '../components/AiAssistant.vue' // 助手独立按批次与 SKU 挂载，不阻断证据与复核。
import { decisionWarningText, saleStatusLabel } from '../utils/saleStatus' // SKU 经营状态和警告统一显示中文。
import { displayAverageDaily } from '../utils/averageDaily' // 与列表共用两位小数展示口径。
interface SalesItem { sale_date: string; sold_units: number; stockout: boolean; included: boolean; inferred_zero?: boolean } // 推定零与导入文件中实际记录的零销量分开标识，旧批次可不带该字段。
interface WarningItem { code: string; message: string } // 缺失、异常和空窗沿用服务端原文。
interface ReviewRecord { id: number; batch_id: number; sku_code: string; action: 'confirm' | 'adjust' | 'needs_data'; original_units: number | null; final_units: number | null; reason: string | null; operator_id: number; created_at: string; rule_snapshot?: { stock_days?: number; rule_version?: string } } // 历史复核展示当时选择的备货天数。
interface ReviewPayload { action: ReviewRecord['action']; stock_days?: number; final_units?: number; reason?: string } // 有确定参考量时提交所选备货天数。
interface DecisionDetail { // 与决策详情接口的证据字段保持一一对应。
  batch_id: number // 检查响应是否属于 URL 中的批次。
  sku_code: string // 检查响应是否属于 URL 中的 SKU。
  as_of_date: string // 历史批次的库存快照日期。
  rule_version: string // 说明本次计算采用的规则版本。
  style_code: string // 款号来自该批次导入。
  style_name: string // 款式名称来自该批次导入。
  color: string // 颜色是 SKU 身份的一部分。
  size: string // 尺码是 SKU 身份的一部分。
  sale_status: string // 特殊经营状态不能被自动建议覆盖。
  supplier_code: string // 供应商代码来自该批次。
  supplier_name: string | null // 供应商名称可能不存在。
  risk: string // 风险只使用后端结论。
  inventory_units: number | null // 缺行与零库存必须区分。
  coverage_days_display: string | null // 只显示后端向下取整的整数文案。
  coverage_days_raw: string | null // 精确分数仅用于公式解释，不作为展示天数。
  start_sale_date?: string | null // 开始在售日期可为空：历史批次不能把缺行推定为零。
  sales_start_date: string // 实际统计窗口起点；新品从开始在售日期而非固定十四天前开始。
  sales_end_date: string // 统计窗口终点。
  recorded_days: number // 后端口径下实际记录的日期数，不含推定零日。
  missing_days: number // 实际统计窗口内无原始销售记录的日期数；已知开售日期时按零推定。
  stockout_days: number // 断货日不属于有效日。
  valid_days: number // 已知开售日期时包含推定零日；旧版未知日期仍用已记录日口径。
  total_sold_units: number // 有效日原始销量合计。
  sales_items: SalesItem[] // 逐日真实记录与后端明确标识的推定零日可供核对。
  average_daily_units_raw: string | null // 原始 U/D 不因显示取整而丢失。
  average_daily_units_display: number | null // 历史响应可能只有旧展示整数。
  average_daily_units_display_2dp?: string | null // 列表和详情共用后端两位小数展示值。
  lead_time_days: number | null // 缺少交期时保持未知。
  stock_days: number | null // 无确定参考量时可为空；有参考量时为本次试算天数。
  target_days: number | null // 交期加到货后备货天数。
  target_end_date: string | null // 交期目标日从批次基准日计算。
  target_units_raw: string | null // 目标库存可为精确分数。
  calculation: string | null // 后端使用原始精度构造的真实计算式。
  recommendation_units: number | null // null 不能被渲染成零件。
  warnings: WarningItem[] // 包含阻断原因和到货前空窗。
  latest_review: ReviewRecord | null // 最近一次复核来自服务端持久记录。
  review_history: ReviewRecord[] // 同批次同 SKU 的追加式历史。
} // 结束详情字段声明。
const route = useRoute() // 详情上下文由 URL 唯一指定。
const router = useRouter() // 用户切换全局批次时返回列表。
const batches = useBatchStore() // 顶部可核对所选历史批次名称。
const detail = ref<DecisionDetail | null>(null) // 换地址立刻清空旧证据。
const loading = ref(false) // 等待时不显示过期结果。
const error = ref('') // 失败时保留返回与重试入口。
const finalUnits = ref('') // 最终补货量按服务端建议预填。
const stockDays = ref('7') // 详情修改备货天数后向服务端请求重新计算。
const stockDaysLoading = ref(false) // 重算期间不得提交陈旧建议。
const reason = ref('') // 有参考量时备注选填；无确定参考量时填写必需核查备注。
const reviewNoteTemplates = ['不补货（季末清仓）', '数据待补，暂缓判断', '标记有误'] as const // 人工介入常用备注，仅填充输入框，不自动保存。
const saving = ref(false) // 正在提交时拦截第二次点击。
const activeSale = ref<number | null>(null) // 指针与键盘共享销售图的日期读数。
const reviewError = ref('') // 服务端拒绝时展示真实错误而非伪成功。
const savedReview = ref<ReviewRecord | null>(null) // 成功提示只使用后端返回的记录与时间。
let pendingReview: { key: string; payload: ReviewPayload } | null = null // 未知结果的网络重试沿用相同键和正文。
let submissionGeneration = 0 // 换 SKU 时旧提交不能解除新 SKU 的按钮锁。
let generation = 0 // 作废前一批次或前一 SKU 的迟到响应。
let restored = false // 首次刷新历史 URL 不等同于主动切批次。
const returnTo = (): string => typeof route.query.return === 'string' && /^\/(workspace|reviews)(?:[?#]|$)/.test(route.query.return) ? route.query.return : '/workspace' // 只允许返回本站工作台或复核列表，保留其筛选页码。
const detailBatch = computed(() => batches.items.find((item) => item.id === detail.value?.batch_id) ?? null) // 头部快照元数据只取详情所属批次，不用当前指针冒充。
const batchName = computed(() => detailBatch.value?.name ?? `批次 ${detail.value?.batch_id ?? ''}`) // 名称以明确批次 ID 匹配，不拿当前批次冒充历史批次。
const batchCode = (id: number): string => `BATCH #${String(id).padStart(4, '0')}` // 补齐位数只为对齐阅读，编号仍是该批次 ID。
const imported = computed(() => { // 导入时间展示本地钟点与相对时间，解析失败保留原文。
  const value = detailBatch.value?.imported_at ?? ''
  const time = Date.parse(value)
  if (!value || Number.isNaN(time)) return { clock: value || '—', hint: '历史导入时间' }
  const date = new Date(time)
  const pad = (part: number): string => String(part).padStart(2, '0')
  const clock = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
  const offsetMinutes = -date.getTimezoneOffset()
  const zone = `UTC${offsetMinutes >= 0 ? '+' : '-'}${Math.trunc(Math.abs(offsetMinutes) / 60)}`
  if (Date.now() < time) return { clock, hint: zone }
  const delta = Date.now() - time
  const minuteMs = 60000
  const hourMs = 60 * minuteMs
  const dayMs = 24 * hourMs
  const relative = delta < minuteMs ? '刚刚' : delta < hourMs ? `约 ${Math.round(delta / minuteMs)} 分钟前` : delta < dayMs ? `约 ${Math.round(delta / hourMs)} 小时前` : `约 ${Math.round(delta / dayMs)} 天前`
  return { clock, hint: `${zone} · ${relative}` }
})
const salesMaximum = computed(() => Math.max(1, ...(detail.value?.sales_items ?? []).filter((item) => item.included).map((item) => item.sold_units))) // 销售图刻度仅根据服务端逐日件数绘制。
const salesWindowDays = computed(() => { // 新品窗口可能短于十四天；只从服务端起止日期计算日历天数。
  const start = Date.parse(`${detail.value?.sales_start_date ?? ''}T00:00:00Z`)
  const end = Date.parse(`${detail.value?.sales_end_date ?? ''}T00:00:00Z`)
  const days = Math.floor((end - start) / 86400000) + 1
  return Number.isFinite(days) && days > 0 ? days : null
})
const noRecommendationReasons = computed(() => { // 提示中只提升真正阻断建议的原因；一般提醒仍在风险区展示。
  const warnings = detail.value?.warnings ?? []
  const blockers = new Set(['SPECIAL_SALE_STATUS', 'MISSING_INVENTORY', 'INVALID_INVENTORY', 'MISSING_LEAD_TIME', 'INVALID_HORIZON', 'INSUFFICIENT_VALID_DAYS', 'NO_VALID_SALES_DAYS', 'ZERO_SALES'])
  const reasons = warnings.filter((item) => blockers.has(item.code))
  return reasons.length ? reasons : warnings
})
const salesChart = computed(() => { // 用服务端逐日记录绘制趋势；缺行与断货日不连接成零销量。
  const current = detail.value
  if (!current?.sales_start_date || !current.sales_end_date) return []
  const byDate = new Map((current.sales_items ?? []).map((item) => [item.sale_date, item]))
  const days: { date: string; units: number | null; status: string; inferred: boolean; recordedZero: boolean; x: number; y: number | null }[] = []
  const start = Date.parse(`${current.sales_start_date}T00:00:00Z`)
  const end = Date.parse(`${current.sales_end_date}T00:00:00Z`)
  if (!Number.isFinite(start) || !Number.isFinite(end)) return []
  const count = Math.min(366, Math.floor((end - start) / 86400000) + 1)
  if (count < 1) return []
  const maximum = salesMaximum.value
  for (let index = 0; index < count; index += 1) {
    const date = new Date(start + index * 86400000).toISOString().slice(0, 10)
    const item = byDate.get(date)
    const units = item?.included ? item.sold_units : null
    days.push({ date, units, status: !item ? '缺行（未按零销量处理）' : item.stockout ? '断货日，不计入' : item.inferred_zero ? '推定零销量（非原始记录）' : item.included ? '有效日' : '不计入', inferred: Boolean(item?.inferred_zero), recordedZero: Boolean(item && !item.inferred_zero && item.included && item.sold_units === 0), x: 28 + index * (584 / Math.max(1, count - 1)), y: units === null ? null : 100 - units / maximum * 72 })
  }
  return days
})
const salesSegments = computed(() => { // 断开的记录形成独立线段，不跨缺口插值。
  const segments: string[] = []
  let points: string[] = []
  for (const day of salesChart.value) {
    if (day.y === null) { if (points.length > 1) segments.push(points.join(' ')); points = [] }
    else points.push(`${day.x},${day.y}`)
  }
  if (points.length > 1) segments.push(points.join(' '))
  return segments
})
function showSaleAt(event: MouseEvent): void { // SVG 全幅为热区，吸附最近一天。
  const target = event.currentTarget as SVGSVGElement
  const bounds = target.getBoundingClientRect()
  if (!bounds.width || !salesChart.value.length) return
  const x = (event.clientX - bounds.left) * 640 / bounds.width
  activeSale.value = Math.max(0, Math.min(salesChart.value.length - 1, Math.round((x - 28) / 584 * (salesChart.value.length - 1))))
}
function riskClass(value: string): string { return value === '存在断货风险' ? 'risk' : ['库存偏紧', '需要补货'].includes(value) ? 'warning' : value === '需人工核查' ? 'error' : value === '均值参考性弱' ? 'observe' : 'success' } // 现行风险分类只做展示映射。
function riskMark(value: string): string { return value === '存在断货风险' ? '!' : value === '需人工核查' ? '?' : ['库存偏紧', '需要补货'].includes(value) ? '△' : '✓' } // 状态同时保留文字标记。
async function loadDetail(preserveReview = false): Promise<void> { // 每次按 URL 的复合键读取真实决策证据。
  const version = ++generation // 在发请求前淘汰旧响应。
  if (!preserveReview) detail.value = null // 仅切换对象清空证据；同 SKU 复核刷新保留助手和正在进行的流。
  error.value = '' // 重试或换对象时清掉旧故障。
  loading.value = !preserveReview // 同 SKU 复核刷新保持布局挂载，旧详情只暂留至新详情返回。
  if (!preserveReview) { submissionGeneration += 1; stockDays.value = '7'; stockDaysLoading.value = false; finalUnits.value = ''; reason.value = ''; activeSale.value = null; reviewError.value = ''; savedReview.value = null; pendingReview = null; saving.value = false } // 换对象时废弃旧提交、备货天数与旧证据。
  const id = Number(route.params.batchId) // 路由中的批次不由当前指针代替。
  const code = String(route.params.skuCode) // SKU 编号使用 URL 编码防止路径歧义。
  try { // 后端负责不存在或跨批次时返回 404。
    const result = await apiRequest<DecisionDetail>(`/api/batches/${id}/skus/${encodeURIComponent(code)}${stockDays.value === '7' ? '' : `?stock_days=${stockDays.value}`}`) // 默认七天可省略参数，修改后显式传值。
    if (version !== generation) return // 迟到响应绝不能覆盖新上下文。
    if (result.batch_id !== id || result.sku_code !== code || result.rule_version !== '5' || result.stock_days !== Number(stockDays.value) || !Array.isArray(result.warnings)) throw new ApiError(200, 'INVALID_RESPONSE', 'SKU 数据与所选批次或备货天数不一致，请重试', null) // 不显示错批次或过期的重算结果。
    detail.value = result // 只有匹配对象的响应进入页面。
    if (!preserveReview || stockDaysLoading.value) finalUnits.value = result.recommendation_units === null ? '' : String(result.recommendation_units) // 修改备货天数后按新参考量重置最终量。
    stockDaysLoading.value = false // 当前服务端建议与所选天数已同步。
  } catch (cause) { // 不存在、越权和断网均不展示上一个 SKU。
      if (version === generation) { error.value = cause instanceof ApiError ? cause.message : '决策详情读取失败，请重试'; detail.value = null } // 复核刷新失败也不保留陈旧业务证据。
  } finally { // 前一请求不能解除后一请求的加载状态。
    if (version === generation) loading.value = false // 仅当前请求收尾。
    if (version === generation) stockDaysLoading.value = false // 重算失败时也允许更正备货天数。
  } // 结束读取流程。
} // 结束详情加载。
function reviewLabel(action: ReviewRecord['action']): string { return action === 'confirm' ? '确认建议' : action === 'adjust' ? '调整数量' : '需补数据' } // 历史动作始终附中文说明。
function reviewTime(value: string): string { return Number.isNaN(Date.parse(value)) ? value : new Date(value).toLocaleString('zh-CN') } // 显示服务端时间并按本地时区呈现。
function makePayload(): ReviewPayload | null { // 表单只校验用户能控制的动作和输入，最终规则以服务端为准。
  if (!detail.value || (detail.value.recommendation_units !== null && (stockDaysLoading.value || detail.value.stock_days !== Number(stockDays.value)))) return null // 人工介入不依赖备货参数，可直接保存核查备注。
  reviewError.value = '' // 新一次操作先清除上次错误。
  if (detail.value.recommendation_units === null) { // 真正无确定建议才能写核查备注。
    if (!reason.value.trim()) { reviewError.value = '请填写需核查备注'; return null } // 空白备注不能通过。
    if (reason.value.length > 2000) { reviewError.value = '备注不能超过 2000 字'; return null } // 与服务端字段长度一致。
    return { action: 'needs_data', reason: reason.value.trim() } // 人工介入不传无关备货参数，也不生成最终量。
  } // 结束无建议路径。
  if (!/^(0|[1-9]\d*)$/.test(finalUnits.value) || !Number.isSafeInteger(Number(finalUnits.value)) || Number(finalUnits.value) > 2147483647) { reviewError.value = '最终补货量必须为 0 至 2147483647 的整数'; return null } // 禁止小数、负数、空值与越界值。
  if (reason.value.length > 2000) { reviewError.value = '备注不能超过 2000 字'; return null } // 可选备注或旧版必填原因均受长度限制。
  const adjusted = Number(finalUnits.value) !== detail.value.recommendation_units // 客户端动作依据最终量和只读原参考量决定。
  return { action: adjusted ? 'adjust' : 'confirm', stock_days: detail.value.stock_days ?? 7, final_units: Number(finalUnits.value), ...(reason.value.trim() ? { reason: reason.value.trim() } : {}) } // 服务端按所选备货天数重算。
} // 结束前端输入检查。
function updateStockDays(): void { // 输入变化立即使旧建议失效，合法天数才请求服务端。
  generation += 1
  stockDaysLoading.value = true
  reviewError.value = ''
  savedReview.value = null
  pendingReview = null
  if (!/^[1-9]\d*$/.test(stockDays.value) || Number(stockDays.value) > 365) { reviewError.value = '备货天数必须为 1 至 365 的整数'; stockDaysLoading.value = false; return }
  void loadDetail(true) // 保留备货输入框与旧证据，重算完成前禁用提交。
}
async function submitReview(): Promise<void> { // 一次用户操作使用一个键，未知结果时原样重试。
  if (saving.value || stockDaysLoading.value || !detail.value) return // 不提交尚未重算的旧建议。
  const payload = makePayload() // 提交前检查当前表单。
  if (!payload) return // 错误已在表单展示。
  const version = generation // 请求返回后核对当前页面上下文。
  const submission = submissionGeneration // 旧提交结束不能解锁新对象的提交按钮。
  const batchId = detail.value.batch_id // 只写入详情正在显示的批次。
  const skuCode = detail.value.sku_code // 只写入详情正在显示的 SKU。
  const serialized = JSON.stringify(payload) // 对比未知结果重试的完整请求正文。
  if (!pendingReview || JSON.stringify(pendingReview.payload) !== serialized) pendingReview = { key: crypto.randomUUID(), payload } // 新动作新键，原样重试保留旧键。
  const attempt = pendingReview // 本次网络请求的键与正文不可变。
  saving.value = true // 发送前立即锁定按钮。
  try { // 请求层自动发送会话 cookie 和 CSRF。
    const result = await apiRequest<ReviewRecord>(`/api/batches/${batchId}/skus/${encodeURIComponent(skuCode)}/reviews`, { method: 'POST', headers: { 'Idempotency-Key': attempt.key }, body: JSON.stringify(attempt.payload) }) // 不传伪造系统原建议量。
    if (version !== generation) return // 离开页面后不得显示旧 SKU 的结果。
    if (result.batch_id !== batchId || result.sku_code !== skuCode) throw new ApiError(200, 'INVALID_RESPONSE', '复核结果与当前 SKU 不一致，请重试', null) // 不接收跨对象的响应。
    savedReview.value = result // 成功反馈使用服务端回传记录与时间。
    pendingReview = null // 已确认保存后再次主动复核应生成新键。
    reason.value = '' // 下一次主动提交可以填写新的可选备注或旧版原因。
    finalUnits.value = result.final_units === null ? '' : String(result.original_units ?? result.final_units) // 保持原参考量作为下一次复核起点。
    await loadDetail(true) // 从后端重新取最新状态和完整追加历史。
  } catch (cause) { // 有响应的服务端拒绝与未知结果的网络失败分开处理。
    if (version === generation) { // 旧页面的失败不能落到新页面。
      reviewError.value = cause instanceof ApiError ? cause.message : '保存失败，请重试' // 展示服务端实际业务错误。
      if (cause instanceof ApiError && cause.status > 0 && cause.status !== 408 && cause.status !== 429 && cause.status < 500) pendingReview = null // 明确拒绝时下次是新操作；未知提交结果仍用原键。
    } // 结束当前上下文错误处理。
  } finally { // 即使跳转或出错也释放提交锁。
    if (submission === submissionGeneration) saving.value = false // 只有当前对象的提交才可解除按钮锁。
  } // 结束提交请求。
} // 结束复核保存。
watch(() => [route.params.batchId, route.params.skuCode], () => { void loadDetail() }, { flush: 'sync' }) // 新 URL 同步清空旧证据。
watch(() => batches.revision, () => { if (restored && batches.currentId !== null && Number(route.params.batchId) !== batches.currentId) { generation += 1; detail.value = null; void router.replace('/workspace') } }) // 主动切换全局批次时退出旧详情。
onMounted(async () => { try { await batches.load() } catch { /* 显式 URL 的历史详情不依赖批次列表成功。 */ } restored = true; void loadDetail() }) // 刷新历史地址仍按地址查询。
onUnmounted(() => { generation += 1 }) // 离开页面让网络迟到结果失效。
</script> <!-- 结束仅消费接口的页面逻辑。 -->
<template> <!-- 先看决策，再看复核与支撑证据；原始记录按需展开。 -->
  <section class="workspace-panel decision-page" aria-labelledby="risk-title"> <!-- 共用工作台表面和窄屏边距。 -->
    <RouterLink :to="returnTo()">返回{{ returnTo().startsWith('/reviews') ? '复核记录' : '风险列表' }}</RouterLink> <!-- 按真实来源保留复核或风险列表的筛选与页码。 -->
    <h1 id="risk-title">SKU 决策详情</h1> <!-- 不再把详情称为简单风险提示。 -->
    <p v-if="loading" role="status">正在读取 SKU 决策证据…</p> <!-- 等待时没有旧数据。 -->
    <p v-else-if="error" class="login-error" role="alert">{{ error }} <button type="button" @click="loadDetail()">重试</button></p> <!-- 404 和网络故障均有出口。 -->
    <template v-else-if="detail"> <!-- 仅匹配当前 URL 的数据可见。 -->
      <header class="decision-heading" aria-label="SKU 与所属批次">
        <section class="batch-card decision-sku-card">
          <div class="batch-card-body">
            <div class="batch-identity">
              <p class="batch-hero-kicker">
                <span class="batch-hero-dot" aria-hidden="true"></span>
                所属批次
                <span class="batch-hero-code">· {{ batchCode(detail.batch_id) }}</span>
              </p>
              <h2 class="batch-hero-title">{{ batchName }}</h2>
              <p class="decision-sku-title">{{ detail.style_name }}（{{ detail.style_code }}）· {{ detail.color }} · {{ detail.size }}</p>
              <ul class="batch-hero-tags">
                <li :class="['sku-risk-badge', `workspace-badge--${riskClass(detail.risk)}`]">{{ riskMark(detail.risk) }} {{ detail.risk }}</li>
                <li>{{ saleStatusLabel(detail.sale_status) }}</li>
                <li>{{ detail.recommendation_units === null ? '需人工核查' : '交期＋备货目标规则' }}</li>
                <li>历史快照</li>
                <li>非实时库存</li>
              </ul>
              <p class="decision-sku-meta">SKU {{ detail.sku_code }} · 供应商 {{ detail.supplier_name ?? '—' }}（{{ detail.supplier_code }}）</p>
            </div>
            <dl class="batch-hero-facts">
              <div>
                <span class="batch-fact-icon" aria-hidden="true"><Calendar :size="15" /></span>
                <dt>数据基准日</dt>
                <dd>{{ detail.as_of_date }}<small>营业结束库存快照</small></dd>
              </div>
              <div>
                <span class="batch-fact-icon" aria-hidden="true"><Clock :size="15" /></span>
                <dt>导入时间</dt>
                <dd>{{ imported.clock }}<small>{{ imported.hint }}</small></dd>
              </div>
              <div>
                <span class="batch-fact-icon" aria-hidden="true"><Database :size="15" /></span>
                <dt>统计与规则</dt>
                <dd>最长 14 天销售窗口<small>新品从开始在售日期起算 · 规则版本 {{ detail.rule_version || '—' }} · SKU {{ detail.sku_code }}</small></dd>
              </div>
            </dl>
          </div>
        </section>
      </header>
      <div class="decision-layout"> <!-- 决策与复核优先，AI 不遮挡业务证据。 -->
        <div class="decision-evidence"> <!-- 建议值完全来自服务端，不由可视标记重新计算。 -->
          <section class="decision-section decision-primary" aria-labelledby="recommendation-title">
            <div class="decision-section-head"><span class="decision-node" aria-hidden="true"></span><h2 id="recommendation-title">决策建议 · 人工复核</h2></div>
            <div class="decision-time"><strong>{{ detail.as_of_date }}</strong><span>{{ detail.recommendation_units !== null ? '复核参考补货量' : '需核查数据' }}</span></div>
            <div class="decision-section-body">
              <div class="decision-action-card">
                <div class="decision-recommendation"><div><p class="decision-kicker">系统参考补货量</p><p class="decision-hero"><template v-if="detail.recommendation_units !== null">{{ detail.recommendation_units }} <span>件</span></template><span v-else class="decision-hero-empty">人工介入</span></p><div v-if="detail.recommendation_units === null" class="decision-risk-note" role="status"><strong>无法自动建议，需人工核查：</strong><ul v-if="noRecommendationReasons.length"><li v-for="(warning, index) in noRecommendationReasons" :key="`${warning.code}-${index}`">{{ decisionWarningText(warning, detail.sale_status) }}</li></ul><p v-else>当前数据不足以形成确定建议，请核对下方销售、库存与交期证据。</p></div></div><div v-if="detail.recommendation_units !== null && detail.target_days !== null" class="decision-target"><span>补货目标期</span><strong>{{ detail.target_days }} 天</strong><small>交期 {{ detail.lead_time_days }} 天 + 备货 {{ detail.stock_days }} 天</small></div></div>
                <form class="review-form" @submit.prevent="submitReview">
                  <template v-if="detail.recommendation_units !== null">
                    <div class="review-amounts">
                      <div class="decision-input-field">
                        <label for="stock-days">备货天数（默认 7 天）</label>
                        <input id="stock-days" v-model="stockDays" type="text" inputmode="numeric" autocomplete="off" aria-describedby="stock-days-hint" :disabled="saving" @input="updateStockDays">
                        <small id="stock-days-hint">货到后希望备货的天数；修改后由服务端重新计算参考量。</small>
                        <span v-if="stockDaysLoading && !reviewError" class="decision-meta" role="status">正在按备货天数重算…</span>
                      </div>
                      <div class="decision-input-field">
                        <label for="review-units">最终补货量（件）</label>
                        <input id="review-units" v-model="finalUnits" type="text" inputmode="numeric" autocomplete="off" placeholder="输入非负整数" :disabled="saving">
                      </div>
                    </div>
                    <p class="review-caveat">最终量初始为按备货天数计算的参考量；到货前断货风险单独提示，增加件数不会让货提前到达。保存时按最终量是否相同区分确认与调整。</p>
                    <div class="review-note">
                      <div class="review-note-head"><label for="review-reason">复核备注</label><span class="review-note-tag">选填</span></div>
                      <textarea id="review-reason" v-model="reason" maxlength="2000" rows="3" placeholder="可选：记录补充说明" :disabled="saving"></textarea>
                    </div>
                  </template>
                  <template v-else>
                    <p class="decision-meta">请先核查风险提示，再留下待补数据备注。</p>
                    <div class="review-note">
                      <div class="review-note-head">
                        <label for="review-note">需核查备注</label>
                        <span class="review-note-tag">必填</span>
                      </div>
                      <div class="review-note-templates" aria-label="常用核查备注">
                        <button v-for="template in reviewNoteTemplates" :key="template" type="button" :disabled="saving" @click="reason = template">{{ template }}</button>
                      </div>
                      <textarea id="review-note" v-model="reason" maxlength="2000" rows="3" placeholder="选择常用备注或自行填写需要核查的事项" :disabled="saving"></textarea>
                    </div>
                  </template>
                  <p v-if="reviewError" class="login-error" role="alert">{{ reviewError }}</p>
                  <div class="review-footer">
                    <div class="review-actions">
                      <button class="review-submit" type="submit" :disabled="saving || (detail.recommendation_units !== null && (stockDaysLoading || detail.stock_days !== Number(stockDays)))">
                        <span class="review-submit-icon" aria-hidden="true">✓</span>
                        {{ saving ? '正在保存…' : detail.recommendation_units === null ? '保存核查备注' : Number(finalUnits) !== detail.recommendation_units ? '保存调整' : '确认参考量并保存' }}
                      </button>
                      <button class="review-procure" type="button">通知采购系统</button>
                      <p class="review-actions-hint">保存后写入复核记录，可在本页底部查看历史；通知采购系统尚未接通</p>
                    </div>
                    <p class="review-actions-note">
                      <span aria-hidden="true">ⓘ</span>
                      最终结果以服务端原参考量与人工提交量为准；保存不会更改库存或生成采购单。
                    </p>
                  </div>
                </form>
                <p v-if="savedReview" class="imports-positive" role="status">已保存复核记录 #{{ savedReview.id }} · {{ reviewLabel(savedReview.action) }} · 最终量 {{ savedReview.final_units === null ? '无' : `${savedReview.final_units} 件` }} · {{ reviewTime(savedReview.created_at) }}</p>
              </div>
            </div>
          </section>
          <section class="decision-section decision-sales" aria-labelledby="sales-title">
            <div class="decision-section-head"><span class="decision-node" aria-hidden="true"></span><h2 id="sales-title">卖得怎么样</h2></div>
            <div class="decision-time"><strong>{{ detail.sales_start_date?.slice(5) ?? '—' }} ~ {{ detail.sales_end_date?.slice(5) ?? '—' }}</strong><span>统计窗口 {{ salesWindowDays ?? '—' }} 天</span></div>
            <div class="decision-section-body">
              <p class="decision-statement">共卖 <strong>{{ detail.total_sold_units }}</strong> 件 <span class="decision-equals">→</span> 日均 <strong>{{ displayAverageDaily(detail) === null ? '—' : `约 ${displayAverageDaily(detail)}` }}</strong> 件/天</p>
              <p v-if="detail.start_sale_date" class="decision-meta">开始在售日期 {{ detail.start_sale_date }}；新品只统计开始在售后至基准日、最长 14 天。开始在售后的无记录日由服务端标记为推定零销量，区别于原始记录中的零销量。</p>
              <p v-else class="decision-meta">历史 SKU 未提供开始在售日期：无法确认无记录日是否已开始销售，缺行仍保留缺失，不推定为零销量。</p>
              <figure v-if="salesChart.length" class="decision-sales-chart">
                <svg viewBox="0 0 640 130" role="img" aria-label="逐日有效销量折线图；推定零销量用空心菱形、原始记录零销量用实心圆点；缺行与断货日断开，详细数值见下方逐日记录" @mousemove="showSaleAt" @mouseleave="activeSale = null">
                  <line v-for="tick in [28, 64, 100]" :key="tick" x1="28" :y1="tick" x2="612" :y2="tick" class="sales-grid" />
                  <text x="28" y="15" class="sales-axis-label">销量（件）</text>
                  <text x="23" y="31" class="sales-axis-label" text-anchor="end">{{ salesMaximum }}</text><text x="23" y="103" class="sales-axis-label" text-anchor="end">0</text>
                  <polyline v-for="(segment, index) in salesSegments" :key="index" :points="segment" class="sales-line" />
                  <template v-for="day in salesChart" :key="`zero-${day.date}`">
                    <polygon v-if="day.inferred && day.y !== null" :points="`${day.x},${day.y - 5} ${day.x + 5},${day.y} ${day.x},${day.y + 5} ${day.x - 5},${day.y}`" fill="var(--surface)" stroke="var(--brand-700)" stroke-width="2" aria-hidden="true" />
                    <circle v-else-if="day.recordedZero && day.y !== null" :cx="day.x" :cy="day.y" r="4" fill="var(--brand-700)" stroke="var(--surface)" stroke-width="2" aria-hidden="true" />
                  </template>
                  <circle v-for="(day, index) in salesChart" v-show="day.y !== null" :key="day.date" :cx="day.x" :cy="day.y ?? 0" r="12" class="sales-hit" tabindex="0" :aria-label="`${day.date}：${day.units} 件，${day.status}`" @focus="activeSale = index" @blur="activeSale = null" />
                  <line v-if="activeSale !== null" :x1="salesChart[activeSale]?.x" y1="28" :x2="salesChart[activeSale]?.x" y2="100" class="sales-crosshair" />
                  <text x="28" y="123" class="sales-axis-label">{{ salesChart[0]?.date.slice(5).replace('-', '/') }}</text><text x="612" y="123" class="sales-axis-label" text-anchor="end">{{ salesChart[salesChart.length - 1]?.date.slice(5).replace('-', '/') }}</text>
                </svg>
                <figcaption class="decision-meta">{{ activeSale === null ? '逐日有效销量 · 移动指针或聚焦数据点查看' : `${salesChart[activeSale]?.date} · ${salesChart[activeSale]?.units === null ? salesChart[activeSale]?.status : `${salesChart[activeSale]?.units} 件（${salesChart[activeSale]?.status}）`}` }}</figcaption>
              </figure>
              <details class="decision-disclosure"><summary>查看日均计算说明与逐日销售记录</summary><p>原始计算输入：{{ detail.total_sold_units }} 件 ÷ {{ detail.valid_days }} 有效日 = {{ detail.average_daily_units_raw ?? '—' }} 件/天；界面日均四舍五入保留两位小数、覆盖天数向下取整，仅用于阅读，不参与风险和建议计算。推定零日属于有效日；未推定的缺行和断货日不计入。</p><div v-if="detail.sales_items?.length" class="table-wrap"><table><caption>逐日销售记录与推定零日（未推定的缺行不作为零销量）</caption><thead><tr><th scope="col">日期</th><th scope="col">销量</th><th scope="col">记录状态</th></tr></thead><tbody><tr v-for="sale in detail.sales_items" :key="sale.sale_date"><td>{{ sale.sale_date }}</td><td>{{ sale.sold_units }} 件</td><td>{{ sale.inferred_zero ? '推定零销量（非原始记录）' : sale.stockout ? '原始记录：断货日，不计入' : sale.included ? sale.sold_units === 0 ? '原始记录：零销量，有效日' : '原始记录：有效日' : '原始记录：不计入' }}</td></tr></tbody></table></div></details>
            </div>
          </section>
          <section class="decision-section decision-stock" aria-labelledby="stock-title">
            <div class="decision-section-head"><span class="decision-node" aria-hidden="true"></span><h2 id="stock-title">现在剩多少</h2></div>
            <div class="decision-time"><strong>{{ detail.as_of_date?.slice(5) ?? '—' }}</strong><span>库存快照</span></div>
            <div class="decision-section-body"><p class="decision-statement">库存 <strong>{{ detail.inventory_units === null ? '—' : detail.inventory_units }}</strong> 件 <span class="decision-equals">→</span> 还能卖 <strong>{{ detail.coverage_days_display ?? '无法估算' }}</strong></p><p v-if="detail.inventory_units === null" class="decision-meta">—（缺库存记录）</p><p v-else class="decision-meta">当前可售库存，不包含尚未下单的新订单。</p></div>
          </section>
          <section id="warnings" class="decision-section decision-alerts" tabindex="-1" aria-labelledby="warnings-title">
            <div class="decision-section-head"><span class="decision-node" aria-hidden="true"></span><h2 id="warnings-title">{{ detail.risk === '存在断货风险' && detail.coverage_days_display ? `库存仅覆盖 ${detail.coverage_days_display} · 存在断货风险` : detail.risk }}</h2></div>
            <div class="decision-time"><strong>风险判断</strong><span>服务端结论</span></div>
            <div class="decision-section-body"><p v-if="detail.risk === '存在断货风险' && detail.recommendation_units === 0" class="decision-risk-note">参考量为 0 件仍可能有交期内缺货风险；请核对服务端风险提示。</p><ul v-if="detail.warnings?.length" class="decision-warning-list"><li v-for="(warning, index) in detail.warnings" :key="`${warning.code}-${index}`">{{ decisionWarningText(warning, detail.sale_status) }}</li></ul><p v-else class="decision-meta">暂无额外风险提示</p></div>
          </section>
          <section class="decision-reference" aria-labelledby="reference-title">
            <h2 id="reference-title">备查信息</h2>
            <dl>
              <div><dt>供应商交期</dt><dd>{{ detail.lead_time_days === null ? '—' : `${detail.lead_time_days} 天` }}；从数据基准日起推演交期需求，不代表订单已经提交或供应商承诺到货。</dd></div>
              <div v-if="detail.recommendation_units !== null"><dt>计算参数</dt><dd>备货 {{ detail.stock_days }} 天 · 目标期 {{ detail.target_days === null ? '—' : `${detail.target_days} 天` }} · 交期目标日 {{ detail.target_end_date ?? '—' }} ｜ 规则版本 {{ detail.rule_version }} ｜ 统计窗口 {{ detail.sales_start_date ?? '—' }} 至 {{ detail.sales_end_date ?? '—' }}<details class="decision-disclosure"><summary>查看建议公式与精确计算依据</summary><p>交期＋备货需求目标（原始精度）：{{ detail.target_units_raw === null ? '—' : `${detail.target_units_raw} 件` }}</p><p v-if="detail.calculation && detail.recommendation_units !== null" class="decision-formula">实际计算：{{ detail.calculation }} = {{ detail.recommendation_units }} 件；以未取整日均销量计算目标期需求，先扣可售库存，最后向上取整。到货前断货另行提示。</p><p v-else>当前没有可计算的建议式；不能把缺失建议视作补零。</p></details></dd></div>
              <div class="decision-history"><dt><h2 id="review-history-title">复核历史</h2></dt><dd v-if="!detail.review_history.length">暂无复核记录。</dd><dd v-else><p v-for="record in detail.review_history" :key="record.id">{{ reviewTime(record.created_at) }} · {{ reviewLabel(record.action) }} · {{ record.rule_snapshot?.stock_days == null ? '备货天数未记录' : `备货 ${record.rule_snapshot.stock_days} 天` }} · 原建议 {{ record.original_units === null ? '无' : `${record.original_units} 件` }} → 最终 {{ record.final_units === null ? '无' : `${record.final_units} 件` }} · {{ record.reason ?? '无备注' }} · 复核人 #{{ record.operator_id }}</p></dd></div>
            </dl>
          </section>
        </div>
        <AiAssistant
          :key="`${detail.batch_id}:${detail.sku_code}`"
          :batch-id="detail.batch_id"
          :sku-code="detail.sku_code"
          :has-recommendation="detail.recommendation_units !== null"
        />
      </div>
    </template> <!-- 结束当前详情。 -->
  </section> <!-- 结束决策详情。 -->
</template> <!-- 结束页面模板。 -->
