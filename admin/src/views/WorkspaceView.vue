<script setup lang="ts"> // 第一步：列表只消费服务端的快照、风险和展示整数，不在浏览器计算业务阈值。
import { computed, onMounted, ref, watch } from 'vue'; // 查询参数和批次指针共同决定页面状态。
import { RouterLink, useRoute, useRouter } from 'vue-router'; // 将筛选及分页保存在可返回的 URL 中。
import {
  ArrowLeftRight,
  ArrowRight,
  Calendar,
  Check,
  CircleQuestionMark,
  Clock,
  Database,
  Eye,
  RotateCcw,
  Search,
  Inbox,
  TriangleExclamationPoint,
  Upload
} from '@lucide/vue'; // 头部动作、批次切换、搜索、状态徽章与操作列使用对应图标。
import { useBatchStore } from '../stores/batches'; // 批次来源始终是服务端当前指针。
import { ApiError, apiPageRequest } from '../api/client'; // 同时获取列表数据与后端分页总数。
import ColumnHelp from '../components/ColumnHelp.vue'; // 点击表头问号可核对业务口径。
import { decisionWarningText } from '../utils/saleStatus'; // 将后端经营状态代码转成运营可读的中文。
import { displayAverageDaily } from '../utils/averageDaily'; // 旧接口缺少两位小数字段时由精确原值补齐展示。
interface RiskRow { // 只声明表格实际展示的后端字段。
  sku_code: string // SKU 标识也是详情 URL 的一部分。
  style_code: string // 款号供运营识别。
  style_name: string // 款式名称来自导入数据。
  color: string // 同款不同色需要分别展示。
  size: string // 每个尺码是独立的决策对象。
  supplier_code: string // 精确供应商筛选使用代码。
  sale_status: string // 服务端状态代码转换为中文经营状态。
  inventory_units: number | null // 缺失库存不得显示为零。
  total_sold_units?: number | null // 有效销售日的原始件数，不使用取整日均倒推。
  valid_days?: number | null // 日均的真实分母，可能包含新品上市后的推定零日。
  sales_start_date?: string | null // 本次窗口实际起点，新品可少于十四天。
  sales_end_date?: string | null // 本次窗口终点。
  start_sale_date?: string | null // 旧批次允许没有首售日期。
  average_daily_units_raw?: string | null // 旧版响应仍提供精确分数，供缺少展示字段时回退。
  average_daily_units_display?: number | null // 极旧版响应的取整显示值仅作最后回退。
  average_daily_units_display_2dp?: string | null // 后端按未取整日均四舍五入展示两位小数。
  coverage_days_display: string | null // 后端已处理不足一天及整数天数的文案。
  lead_time_days: number | null // 交期为空时保持未知。
  recommendation_units: number | null // 零件是有效建议，null 才是不可计算。
  risk: string // 风险分类直接取后端决定。
  review_status: string // 复核状态和风险相互独立。
  warnings: { code: string; message: string }[] // 提示内容由服务端给出。
} // 结束表格行类型。
const risks = ['需人工核查', '存在断货风险', '库存偏紧', '需要补货', '均值参考性弱', '库存充足'] as const // 仅提供现行风险分类。
const reviews = ['待处理', '已确认', '已调整', '待补数据'] as const // 只发送接口支持的复核值。
const sorts = [{ value: 'risk', label: '风险优先（默认）' }, { value: 'sku_code', label: 'SKU 编号' }, { value: 'coverage_days', label: '覆盖天数' }, { value: 'recommendation_units', label: '建议量' }] as const // 白名单不提供服务端尚未支持的交期排序。
const coverageBlockers = new Set(['SPECIAL_SALE_STATUS', 'MISSING_INVENTORY', 'INVALID_INVENTORY', 'MISSING_LEAD_TIME', 'INVALID_HORIZON', 'INSUFFICIENT_VALID_DAYS', 'NO_VALID_SALES_DAYS', 'ZERO_SALES']) // 不把一般销售提示误当成覆盖天数缺失的原因。
function coverageReasons(row: RiskRow): string[] { // 服务端决定缺失原因，经营状态代码只在显示时转为中文。
  const reasons = row.warnings?.filter((notice) => coverageBlockers.has(notice.code)).map((notice) => decisionWarningText(notice, row.sale_status)) ?? []
  return reasons.length ? reasons : ['暂无法估算，请查看详情']
}
const pageSize = 20 // 与后端默认分页大小一致。
const minuteMs = 60000 // 相对时间按分钟起算。
function batchCode(id: number): string { // 补齐位数只为对齐阅读，编号仍是该批次 ID。
  return `BATCH #${String(id).padStart(4, '0')}`
}
function relativeTime(delta: number): string { // 用导入时刻和当前时间的差值描述，不写死时区文案。
  const hourMs = 60 * minuteMs
  const dayMs = 24 * hourMs
  if (delta < minuteMs) return '刚刚'
  if (delta < hourMs) return `约 ${Math.round(delta / minuteMs)} 分钟前`
  if (delta < dayMs) return `约 ${Math.round(delta / hourMs)} 小时前`
  return `约 ${Math.round(delta / dayMs)} 天前`
}
function formatImported(value: string): { clock: string; hint: string } { // 无法解析时保留原文。
  const time = Date.parse(value)
  if (Number.isNaN(time)) return { clock: value, hint: '历史导入时间' }
  const date = new Date(time)
  const pad = (value: number): string => String(value).padStart(2, '0')
  const clock = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
  if (Date.now() < time) return { clock, hint: '' }
  return { clock, hint: relativeTime(Date.now() - time) }
}
const batches = useBatchStore() // 顶栏、筛选及表格读取同一个当前批次。
const route = useRoute() // 地址栏是筛选和返回位置的唯一来源。
const router = useRouter() // 交互只修改 URL，不另外维护筛选副本。
const rows = ref<RiskRow[]>([]) // 新批次和新查询开始前即清空旧行。
const total = ref(0) // 页数来自后端 meta.total，不能用当前行数推测。
const loading = ref(false) // 加载时隐藏所有旧行。
const error = ref('') // 请求失败提供显式重试。
const batchError = ref('') // 指针恢复失败与列表失败分开，不能被后续行查询清除。
const batchLoading = ref(false) // 恢复或重试批次指针期间不要误报无批次。
const switching = ref(false) // 同一页面内防止重复切批次。
let generation = 0 // 每次查询和离开页面都让迟到响应失效。
const value = (key: string): string => typeof route.query[key] === 'string' ? route.query[key] as string : '' // 忽略数组型或无效 URL 参数。
const keyword = computed(() => value('q')) // 搜索框直接回显当前地址栏。
const supplier = computed(() => value('supplier')) // 使用精确的供应商代码筛选。
const risk = computed(() => risks.find((item) => item === value('risk')) ?? '') // 非白名单参数不发往接口。
const review = computed(() => reviews.find((item) => item === value('review')) ?? '') // 非白名单参数不发往接口。
const sort = computed(() => sorts.find((item) => item.value === value('sort'))?.value ?? 'risk') // 未知排序恢复默认。
const page = computed(() => { const candidate = Number(value('page')); return Number.isSafeInteger(candidate) && candidate > 0 ? candidate : 1 }) // 非法页码回退首屏。
const maxPage = computed(() => Math.max(1, Math.ceil(total.value / pageSize))) // 后端总数决定可用页面。
const imported = computed(() => formatImported(batches.current?.imported_at ?? '')) // 头部展示本地时间和相对时间。
const rangeStart = computed(() => total.value === 0 ? 0 : (page.value - 1) * pageSize + 1) // 当前页第一条的序号。
const rangeEnd = computed(() => Math.min(page.value * pageSize, total.value)) // 当前页最后一条不超过总数。
const hasFilters = computed(() => Boolean(keyword.value || supplier.value || risk.value || review.value || sort.value !== 'risk')) // 区分空批次和无匹配结果。
function updateQuery(changes: Record<string, string | number | undefined>): void { // 所有筛选动作保持其他条件且重置页码。
  const query = { ...route.query, ...changes } // 不丢失当前列表的其余 URL 条件。
  for (const [key, entry] of Object.entries(query)) if (entry === '' || entry === undefined || entry === 1 && key === 'page') delete query[key] // 移除空筛选和首页冗余参数。
  void router.push({ name: 'workspace', query }) // 返回详情时可以用原 URL 恢复筛选。
} // 结束地址栏更新。
function submitSearch(event: Event): void { // 搜索框只在明确提交时请求后端。
  const form = event.currentTarget as HTMLFormElement // 从实际提交的输入读取文本。
  const input = form.elements.namedItem('keyword') as HTMLInputElement // 避免本地草稿在请求中途改变查询。
  updateQuery({ q: input.value.trim().slice(0, 200), page: undefined }) // 服务端关键词最多两百字。
} // 结束搜索提交。
function clearFilters(): void { updateQuery({ q: undefined, supplier: undefined, risk: undefined, review: undefined, sort: undefined, page: undefined }) } // 清除条件后返回默认风险顺序。
function listPath(id: number): string { // 只把受支持的值编码到服务器请求。
  const params = new URLSearchParams({ page: String(page.value), page_size: String(pageSize), sort: sort.value }) // 页码和白名单排序由服务器执行。
  if (keyword.value) params.set('q', keyword.value.slice(0, 200)) // URLSearchParams 负责转义中文和特殊字符。
  if (supplier.value) params.set('supplier', supplier.value.slice(0, 80)) // 供应商为精确代码，不查供应商名称。
  if (risk.value) params.set('risk', risk.value) // 使用后端计算风险筛选。
  if (review.value) params.set('review', review.value) // 复核状态在服务器筛选。
  return `/api/batches/${id}/skus?${params.toString()}` // 批次 ID 不从旧行读取。
} // 结束列表地址构造。
async function loadRows(): Promise<void> { // 当前批次和 URL 变化时重新获取一页真实数据。
  const version = ++generation // 先作废上一轮请求，防止跨批次混入。
  rows.value = [] // 加载、失败、无批次均不展示过期数据。
  total.value = 0 // 当前页数也不得沿用上一批次。
  error.value = '' // 新请求开始后清除旧错误。
  if (batchError.value) { loading.value = false; return } // 指针恢复失败时不暴露旧批次列表入口。
  const id = batches.currentId // 捕获目标批次，响应只接受同一指针。
  if (id === null) { loading.value = false; return } // 无批次时结束先前的加载状态。
  loading.value = true // 加载阶段显式展示等待。
  try { // 只使用服务端给出的值和排序。
    const result = await apiPageRequest<{ batch_id: number; items: RiskRow[] }>(listPath(id)) // 同一响应中读取数据和总数。
    if (version !== generation || id !== batches.currentId) return // 迟到响应和旧批次一律抛弃。
    if (result.data.batch_id !== id || !Array.isArray(result.data.items)) throw new ApiError(200, 'INVALID_RESPONSE', '列表批次或数据格式不正确，请重试', null) // 响应错批次不能当作空列表。
    rows.value = result.data.items // 当前页的真实 SKU 才能进入表格。
    total.value = result.total // 服务端筛选后的总数决定分页。
  } catch (cause) { // 后端 404、网络失败和超时均提供重试。
    if (version === generation && id === batches.currentId) error.value = cause instanceof ApiError ? cause.message : '列表加载失败，请重试' // 失败不留旧行。
  } finally { // 旧请求不能解除新请求的加载态。
    if (version === generation) loading.value = false // 只有当前轮结束才恢复可操作列表。
  } // 结束当前页读取。
} // 结束列表请求。
async function restoreBatch(): Promise<void> { // 刷新后先读取服务端当前指针。
  batchLoading.value = true // 避免首次加载短暂闪现无批次。
  error.value = '' // 新的恢复操作清除旧列表错误。
  batchError.value = '' // 重试时清除旧的批次恢复错误。
  try { await batches.load() } catch (cause) { batchError.value = cause instanceof ApiError ? cause.message : '批次加载失败，请重试' } finally { batchLoading.value = false } // 指针失败单独保留，不被列表查询掩盖。
  if (!batchError.value && batches.currentId !== null) await loadRows() // 指针未改变时仍主动查询首屏。
} // 结束批次恢复。
async function switchBatch(event: Event): Promise<void> { // 工作台可直接切换已导入的历史批次。
  const target = Number((event.target as HTMLSelectElement).value) // 仅从历史列表中的选项读取目标 ID。
  if (switching.value || target === batches.currentId) return // 同一指针不发重复写请求。
  switching.value = true // 锁住连续选择。
  error.value = '' // 新动作清除旧错误。
  try { await batches.switchTo(target) } catch (cause) { // 写入超时时重新读取真实服务端指针。
    if (cause instanceof ApiError && cause.code === 'TIMEOUT') { // 超时不等于写请求没有提交。
      await restoreBatch() // 向后端核对当前批次而不信任旧选择框。
      if (!batchError.value && batches.currentId !== target) error.value = '切换请求超时，已刷新当前批次，请核对后重试' // 指针已是目标值时保持正常列表可见。
    } else error.value = cause instanceof ApiError ? cause.message : '切换批次失败，请重试' // 明确失败保留错误提示。
    ;(event.target as HTMLSelectElement).value = String(batches.currentId ?? '') // 原生选择框与刷新后的指针同步。
  } finally { switching.value = false } // 请求收尾恢复切换控件。
} // 结束批次切换。
function rowLink(row: RiskRow): string { return `/batches/${batches.currentId}/skus/${encodeURIComponent(row.sku_code)}?return=${encodeURIComponent(route.fullPath)}`; } // 保留完整列表 URL 作为返回位置。
// 纯展示映射：根据服务端返回的风险枚举映射标签与覆盖进度条样式，不在前端重算阈值。
function riskClass(value: string): string {
  if (value === '存在断货风险') return 'risk';
  if (value === '库存偏紧' || value === '需要补货') return 'warning';
  if (value === '需人工核查') return 'error';
  if (value === '均值参考性弱') return 'observe';
  return 'success';
}
// 纯展示映射：为复核状态匹配对应的圆点语义色。
function reviewDotClass(value: string): string {
  if (value === '已确认') return 'confirmed';
  if (value === '已调整') return 'adjusted';
  if (value === '待补数据') return 'needs-data';
  return 'pending';
}
watch(() => [batches.currentId, route.fullPath], () => { void loadRows() }, { flush: 'sync' }) // 批次切换或筛选改变时同步清空旧行。
onMounted(() => { void restoreBatch() }) // 首次进入恢复服务端当前批次。
</script> <!-- 结束查询状态逻辑。 -->
<template> <!-- 服务端风险状态与分页结果清晰呈现。 -->
  <section class="workspace-home" aria-labelledby="workspace-title"> <!-- 所有内容位于受保护的工作台区域。 -->
    <header class="workspace-head"> <!-- 顶部保留清晰标题、快照边界说明与真实导入入口。 -->
      <div class="workspace-head-copy">
        <h1 id="workspace-title">补货工作台</h1>
        <p class="muted">按批次快照核对断货风险与补货建议，所有数值均为历史快照，非实时库存。</p>
      </div>
      <div class="workspace-head-actions">
        <RouterLink to="/imports" class="workspace-primary-action"><Upload :size="16" aria-hidden="true" />导入新批次</RouterLink>
      </div>
    </header>
    <section v-if="batches.items.length || batches.current" class="batch-card" aria-label="批次切换与当前生效批次"> <!-- 批次筛选置顶，切换后下方的快照信息与列表同步变化。 -->
      <div v-if="batches.items.length" class="batch-card-switch">
        <div class="workspace-switch-copy">
          <ArrowLeftRight :size="18" aria-hidden="true" />
          <div><label for="workspace-batch">切换批次</label><p>切换后列表、筛选与详情将同步到所选快照</p></div> <!-- 选择框具有可访问的名称。 -->
        </div>
        <div class="batch-switch-controls">
          <select id="workspace-batch" :value="batches.currentId ?? ''" :disabled="switching" @change="switchBatch"> <!-- 后端确认前保留当前值。 -->
            <option v-for="batch in batches.items" :key="batch.id" :value="batch.id">{{ batch.name }} · 基准日 {{ batch.as_of_date }}</option> <!-- 每个批次用名称和基准日区分。 -->
          </select>
          <span class="batch-switch-count">共 {{ batches.items.length }} 个历史批次</span>
          <RouterLink to="/imports" class="batch-manage-link">批次管理 <ArrowRight :size="14" aria-hidden="true" /></RouterLink>
          <span v-if="switching" class="batch-switching" role="status">正在切换批次…</span> <!-- 请求期间有明确状态。 -->
        </div>
      </div>
      <div v-if="batches.current" class="batch-card-body"> <!-- 当前生效批次身份与三项快照事实。 -->
        <div class="batch-identity current-batch">
          <p class="batch-hero-kicker"><span class="batch-hero-dot" aria-hidden="true"></span>当前生效批次<span class="batch-hero-code">· {{ batchCode(batches.current.id) }}</span></p>
          <h2 class="batch-hero-title">{{ batches.current.name }}</h2>
          <ul class="batch-hero-tags"><li class="batch-tag--verified">数据已校验</li><li>历史快照</li><li>非实时库存</li></ul> <!-- 仅通过校验的工作簿才会入库，且不代表实时库存。 -->
        </div>
        <dl class="batch-hero-facts">
          <div><span class="batch-fact-icon" aria-hidden="true"><Calendar :size="15" /></span><dt>数据基准日</dt><dd>{{ batches.current.as_of_date }}<small>营业结束库存快照</small></dd></div>
          <div><span class="batch-fact-icon" aria-hidden="true"><Clock :size="15" /></span><dt>导入时间</dt><dd>{{ imported.clock }}<small v-if="imported.hint">{{ imported.hint }}</small></dd></div>
          <div><span class="batch-fact-icon" aria-hidden="true"><Database :size="15" /></span><dt>统计与规则</dt><dd>最长 14 天销售窗口<small>新品从开始在售日期起算 · {{ batches.current.sku_count }} 个 SKU</small></dd></div>
        </dl>
      </div>
    </section> <!-- 结束合并后的批次模块。 -->
    <p v-if="batchError || error" class="login-error" role="alert">{{ batchError || error }} <button type="button" @click="batchError || batches.currentId === null ? restoreBatch() : loadRows()">重试</button></p> <!-- 两类错误都能通过正确入口重试。 -->
    <p v-if="batchLoading || loading || switching" role="status">正在读取当前批次 SKU…</p> <!-- 不在新查询加载时展示旧行。 -->
    <p v-else-if="batchError || error" class="muted">当前列表不可用，可重试或前往<RouterLink to="/imports">数据导入</RouterLink>检查批次。</p> <!-- 错误不伪装成空列表。 -->
    <section v-else-if="!batches.current" class="workspace-card workspace-empty-card" aria-labelledby="workspace-empty-title"> <!-- 无批次时展示可操作的居中空状态，正常列表不受影响。 -->
      <span class="workspace-empty-icon" aria-hidden="true"><Inbox :size="26" :stroke-width="1.8" /></span>
      <h2 id="workspace-empty-title">还没有可查看的补货批次</h2>
      <p>暂无批次，请先导入补货数据工作簿；导入后即可查看 SKU 风险与补货参考量。</p>
      <RouterLink to="/imports" class="workspace-empty-action">前往导入 <ArrowRight :size="16" aria-hidden="true" /></RouterLink>
    </section> <!-- 空状态由独立卡片承载，不显示空表格或虚构统计。 -->
    <section v-else-if="batches.current" class="workspace-card" aria-labelledby="workspace-list-title"> <!-- 将筛选、表格与分页整合在统一的卡片容器中。 -->
      <header class="workspace-card-head">
        <div>
          <h2 id="workspace-list-title">SKU 风险明细</h2>
          <p class="workspace-card-meta">共 {{ total }} 条结果 · 第 {{ page }} / {{ maxPage }} 页 · 基准日 {{ batches.current.as_of_date }} · 规则版本 {{ batches.current.rule_version }}</p>
        </div>
      </header>
      <div class="workspace-card-filters"> <!-- 搜索栏与四项筛选控件位于卡片上部，与下方表格自然衔接。 -->
        <form class="workspace-search-bar" :key="route.fullPath" @submit.prevent="submitSearch"> <!-- URL 变化后输入草稿也与当前筛选一致。 -->
          <label for="sku-keyword" class="visually-hidden">SKU / 款式关键词</label> <!-- 保留无障碍标签，明确服务端的模糊匹配范围。 -->
          <div class="workspace-search-box">
            <Search class="workspace-search-icon" :size="17" aria-hidden="true" />
            <input
              id="sku-keyword"
              name="keyword"
              type="search"
              maxlength="200"
              :value="keyword"
              placeholder="搜索 SKU、款号或款式名称，例如 ST-T16 / 藏蓝 / DEMO-BASE"
            />
            <kbd class="workspace-search-kbd" aria-hidden="true">Enter</kbd>
          </div>
          <button type="submit" class="workspace-search-submit">
            <Search :size="15" aria-hidden="true" />
            <span>搜索</span>
          </button>
        </form> <!-- 结束搜索表单。 -->
        <div :class="['workspace-filter-row', { 'workspace-filter-row--active': hasFilters }]"> <!-- 四个条件均分一行，存在已选条件时在末尾露出清除入口。 -->
          <label class="workspace-filter-field">
            <span>供应商代码</span>
            <input
              aria-label="供应商代码"
              :value="supplier"
              maxlength="80"
              placeholder="输入完整代码"
              @change="updateQuery({ supplier: ($event.target as HTMLInputElement).value.trim(), page: undefined })"
            />
          </label> <!-- 精确代码而不是推测供应商名单。 -->
          <label class="workspace-filter-field">
            <span>风险状态</span>
            <select
              aria-label="风险状态"
              :value="risk"
              @change="updateQuery({ risk: ($event.target as HTMLSelectElement).value, page: undefined })"
            >
              <option value="">全部风险</option>
              <option v-for="item in risks" :key="item" :value="item">{{ item }}</option>
            </select>
          </label> <!-- 风险值来自后端枚举。 -->
          <label class="workspace-filter-field">
            <span>复核状态</span>
            <select
              aria-label="复核状态"
              :value="review"
              @change="updateQuery({ review: ($event.target as HTMLSelectElement).value, page: undefined })"
            >
              <option value="">全部状态</option>
              <option v-for="item in reviews" :key="item" :value="item">{{ item }}</option>
            </select>
          </label> <!-- 状态筛选独立于风险。 -->
          <label class="workspace-filter-field">
            <span>排序</span>
            <select
              aria-label="排序"
              :value="sort"
              @change="updateQuery({ sort: ($event.target as HTMLSelectElement).value, page: undefined })"
            >
              <option v-for="item in sorts" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label> <!-- 只暴露实际支持的白名单。 -->
          <button v-if="hasFilters" class="workspace-clear-btn" type="button" @click="clearFilters">
            <RotateCcw :size="14" aria-hidden="true" />
            <span>清除条件</span>
          </button> <!-- 无匹配时可恢复默认列表。 -->
        </div> <!-- 结束选择器行。 -->
      </div> <!-- 结束筛选区。 -->
      <div v-if="!rows.length && total === 0" class="workspace-empty-state"> <!-- 区分空批次与空筛选结果。 -->
        <p class="muted">{{ hasFilters ? '没有匹配的 SKU，请调整或清除条件。' : '此批次没有可展示的 SKU，请检查导入数据。' }}</p>
        <button v-if="hasFilters" type="button" class="workspace-clear-btn" @click="clearFilters">清除条件</button>
        <RouterLink v-else to="/imports" class="batch-manage-link">查看导入批次 <ArrowRight :size="14" aria-hidden="true" /></RouterLink>
      </div>
      <div v-else-if="!rows.length" class="workspace-empty-state"> <!-- 数据减少后的越界页仍有出口。 -->
        <p class="muted">此页没有 SKU。</p>
        <button type="button" class="workspace-clear-btn" @click="updateQuery({ page: maxPage })">返回最后一页</button>
      </div>
      <template v-else> <!-- 列表内所有指标均来自同一服务端结果。 -->
        <div class="table-wrap workspace-table-wrap">
          <table class="workspace-table">
            <thead>
              <tr>
                <th scope="col" class="sku-col-item">款式 / 颜色 / SKU</th>
                <th scope="col" class="sku-col-center sku-col-risk">风险状态</th>
                <th scope="col" class="sku-col-center">尺码</th>
                <th scope="col" class="sku-col-num">可售件数</th>
                <th scope="col" class="sku-col-num">销量 <ColumnHelp title="销量" description="第一行显示近期有效日的原始销量合计与有效天数，第二行显示有效日均销量四舍五入保留两位小数（例如 2.357142 显示 2.36 件/天）。" note="统计窗口截至数据基准日，最长 14 天；新 SKU 从开始在售日期起算。断货日不计入有效日；开始在售后无记录的日期按零销量补齐，未知开始在售日期的旧批次缺行仍是缺行。详情可核对逐日来源；显示值不参与风险或建议量计算。" /></th>
                <th scope="col" class="sku-col-center">覆盖天数 <ColumnHelp title="覆盖天数" description="按本批次的当前可售库存除以近期有效销售日的日均销量，估算现有库存还能卖多少天；不把尚未到货的货算进当前库存。" note="页面显示整数天；风险判断使用未取整的原始结果。无法估算时，本列显示服务端给出的原因，可进入详情核对。" /></th>
                <th scope="col" class="sku-col-num">交期 <ColumnHelp title="交期" description="从作出本次补货决策到货物预计可到达所需的自然日数；与到货后的备货天数共同决定补货目标水位。" note="交期来自导入数据，不表示订单已经提交或供应商承诺到货。" /></th>
                <th scope="col" class="sku-col-num sku-col-reference">建议补货量 <ColumnHelp title="建议补货量" description="默认备货 7 天：有效日均销量 ×（供应商交期＋备货天数）减去可售库存，向上取整且不小于零；详情可调整备货天数。" note="到货前断货单独提示；无法计算显示「人工介入」，零件是有效建议。" /></th>
                <th scope="col" class="sku-col-review">复核状态 <ColumnHelp title="复核状态" description="记录运营人员是否已核对并处理该批次该 SKU 的补货建议。进入「查看详情」后由运营人员确认建议、调整数量或留下待补数据备注。" note="待处理：尚未复核；已确认：接受建议；已调整：修改建议量；待补数据：已记录需核查的信息。复核不等于采购下单。" /></th>
                <th scope="col" class="sku-col-action">操作</th>
              </tr>
            </thead> <!-- 表头对应验收字段。 -->
            <tbody>
              <tr v-for="row in rows" :key="row.sku_code">
                <th scope="row" class="sku-col-item">
                  <div class="sku-name">{{ row.style_name }}（{{ row.style_code }}）</div>
                  <div class="sku-meta">{{ row.color }} · {{ row.sku_code }}</div>
                </th>
                <td class="sku-col-center sku-col-risk">
                  <span :class="['workspace-badge', 'sku-risk-badge', `workspace-badge--${riskClass(row.risk)}`]">
                    <TriangleExclamationPoint v-if="['存在断货风险', '库存偏紧', '需要补货'].includes(row.risk)" :size="13" aria-hidden="true" />
                    <CircleQuestionMark v-else-if="row.risk === '需人工核查'" :size="13" aria-hidden="true" />
                    <Eye v-else-if="row.risk === '均值参考性弱'" :size="13" aria-hidden="true" />
                    <Check v-else :size="13" aria-hidden="true" />
                    <span>{{ row.risk }}</span>
                  </span>
                </td>
                <td class="sku-col-center"><span class="sku-size-chip">{{ row.size }}</span></td>
                <td class="sku-col-num">
                  <template v-if="row.inventory_units !== null"><span class="sku-num">{{ row.inventory_units }}</span><span class="sku-unit"> 件</span></template>
                  <span v-else class="sku-empty">—</span>
                </td>
                <td class="sku-col-num sku-sales">
                  <span v-if="row.total_sold_units != null && row.valid_days != null" class="sku-sales-total">共售 {{ row.total_sold_units }} 件 / {{ row.valid_days }} 有效日</span>
                  <span v-if="displayAverageDaily(row) !== null" class="sku-rate"><span class="sku-num">约 {{ displayAverageDaily(row) }}</span><span class="sku-unit"> 件/天</span></span>
                  <span v-else class="sku-empty">—</span>
                </td>
                <td class="sku-coverage-cell">
                  <span v-if="row.coverage_days_display !== null" :class="['sku-coverage', `sku-coverage--${riskClass(row.risk)}`]">{{ row.coverage_days_display }}</span>
                  <span v-else class="sku-coverage-reasons"><span v-for="(reason, index) in coverageReasons(row)" :key="index">{{ reason }}</span></span>
                </td>
                <td class="sku-col-num">
                  <template v-if="row.lead_time_days !== null"><span class="sku-num">{{ row.lead_time_days }}</span><span class="sku-unit"> 天</span></template>
                  <span v-else class="sku-empty">—</span>
                </td>
                <td class="sku-col-num sku-col-reference">
                  <template v-if="row.recommendation_units !== null"><span :class="['sku-num', row.recommendation_units > 0 ? 'sku-rec--positive' : 'sku-rec--zero']">{{ row.recommendation_units }}</span><span class="sku-unit"> 件</span></template>
                  <span v-else class="sku-empty">人工介入</span>
                </td>
                <td class="sku-col-review">
                  <span class="sku-review-status">
                    <span :class="['sku-review-dot', `sku-review-dot--${reviewDotClass(row.review_status)}`]" aria-hidden="true"></span>
                    <span>{{ row.review_status }}</span>
                  </span>
                </td>
                <td class="sku-col-action">
                  <RouterLink :to="rowLink(row)" class="sku-detail-link">
                    <span>查看详情</span>
                    <ArrowRight :size="14" aria-hidden="true" />
                  </RouterLink>
                  <RouterLink v-if="row.risk === '存在断货风险' && row.recommendation_units === 0" :to="`${rowLink(row)}#warnings`" class="sku-warning-link">查看风险提示</RouterLink>
                </td>
              </tr>
            </tbody> <!-- 到货前断货但参考量为零的提示入口始终可见。 -->
          </table>
        </div> <!-- 表格只在自身横向滚动，不撑宽页面。 -->
        <nav class="workspace-pager workspace-card-pager" aria-label="SKU 分页">
          <span>显示 {{ rangeStart }}–{{ rangeEnd }} 条，共 {{ total }} 条 · 第 {{ page }} / {{ maxPage }} 页</span>
          <div class="workspace-pager-nav">
            <button type="button" :disabled="page <= 1" @click="updateQuery({ page: page - 1 })">上一页</button>
            <span class="workspace-pager-current">{{ page }}</span>
            <button type="button" :disabled="page >= maxPage" @click="updateQuery({ page: page + 1 })">下一页</button>
          </div>
          <span class="workspace-pager-size">每页 {{ pageSize }} 条</span>
        </nav> <!-- 翻页由 URL 触发新的服务端查询。 -->
      </template> <!-- 结束非空列表。 -->
    </section> <!-- 结束筛选与表格整合卡片。 -->
  </section> <!-- 结束工作台。 -->
</template> <!-- 结束页面模板。 -->
<style scoped>
.workspace-empty-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 370px;
  padding: 50px 24px;
  text-align: center;
}
.workspace-empty-icon {
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  border: 1px solid #dce7e1;
  border-radius: 14px;
  background: #f5f9f7;
  color: var(--brand-700);
}
.workspace-empty-card h2 {
  margin: 0;
  color: var(--text-primary);
  font-size: 18px;
  font-weight: 700;
}
.workspace-empty-card p {
  max-width: 490px;
  margin: 0;
  color: var(--text-secondary);
  font-size: 14px;
  line-height: 1.7;
}
.workspace-home a.workspace-empty-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 42px;
  margin-top: 8px;
  padding: 8px 18px;
  border: 1px solid #d5e2da;
  border-radius: 10px;
  background: #f7faf8;
  color: var(--brand-700);
  font-size: 14px;
  font-weight: 650;
  text-decoration: none;
}
.workspace-home a.workspace-empty-action:hover {
  border-color: var(--brand-600);
  background: #edf8f2;
  color: var(--brand-800);
}
@media (max-width: 600px) {
  .workspace-empty-card { min-height: 320px; padding: 38px 18px; }
}
</style>
