<script setup lang="ts"> // Excel 工作簿是运营人员的唯一导入入口，数据校验仍由后端统一完成。
import { computed, onMounted, ref } from 'vue'; // 表单、拖拽及预检阶段保持明确状态。
import { useRouter } from 'vue-router'; // 批次切换后退出旧 SKU 上下文。
import { ElButton, ElPopover } from 'element-plus'; // 复用项目主题组件与点击式字段说明。
import {
  ArrowRight,
  CloudUpload,
  FileSpreadsheet,
  Download,
  CheckCircle2,
  AlertCircle,
  X,
  CircleHelp,
  Search,
  RefreshCw
} from '@lucide/vue'; // 上传流程、检查按钮与字段帮助使用 Vue 图标。
import { ApiError, apiRequest, apiBinaryRequest, type ApiIssue } from '../api/client'; // 统一处理请求和文件下载。
import { useBatchStore } from '../stores/batches'; // 批次信息来自服务器。
const batch = useBatchStore(); // 上传完成后刷新全局当前批次。
const router = useRouter(); // 离开详情时不保留旧批次上下文。
const sheets = [ // 供用户理解数据用途；与后端四张工作表契约一致。
  { name: '商品尺码', key: 'skus.csv', purpose: '款式、颜色、尺码、供应商和开始在售日期' }, // 识别每个在售 SKU。
  { name: '每日销售', key: 'daily_sales.csv', purpose: '近期销售及断货记录；上架后的无记录日按零销量补齐' }, // 计算有效销售速度。
  { name: '当前库存', key: 'inventory.csv', purpose: '基准日可售库存' }, // 计算库存覆盖天数。
  { name: '供应商交期', key: 'suppliers.csv', purpose: '供应商名称及补货交期天数' } // 交期直接决定风险目标与参考量。
] as const; // 工作表信息不包含虚构业务数据。
const flowSteps = [ // 导入流程介绍与图三步骤文案一致，不入库提醒写在第二步。
  '选择工作簿',
  '检查数据（不入库）',
  '确认导入（写入批次）',
  '到工作台查看风险'
] as const;
type Summary = { file: string; total_rows: number; valid_rows: number; error_rows: number }; // 服务端保留四类数据摘要。
type Validation = { valid: boolean; files: Record<string, Summary>; issues: ApiIssue[] }; // 预检不产生批次。
const name = ref(''); // 批次名称由用户填写。
const asOfDate = ref(''); // 基准日优先从工作簿的显式库存快照日期预填。
const inspecting = ref(false); // 文件日期识别不入库。
const dateHint = ref(''); // 旧版工作簿或识别失败时提示人工核对。
let fileRevision = 0; // 异步识别不能覆盖后选的文件。
let dateRevision = 0; // 异步识别不能覆盖人工输入。
let autoDate = ''; // 更换文件时只替换上一次自动填写的日期。
const workbook = ref<File | null>(null); // 单个 Excel 文件始终只驻留浏览器内存。
const fileInput = ref<HTMLInputElement | null>(null); // 同一入口可点击或拖拽。
const dragging = ref(false); // 拖拽时显示落点状态。
const phase = ref<'idle' | 'validating' | 'invalid' | 'valid' | 'importing' | 'success' | 'failed'>('idle'); // 预检通过不等于正式导入。
const result = ref<Validation | null>(null); // 服务端校验错误用于定位问题。
const message = ref(''); // 上传状态和错误可被屏幕阅读器读取。
const historyError = ref(''); // 历史批次读取错误不覆盖上传错误。
const loadingHistory = ref(false); // 列表有独立加载状态。
const switchingId = ref<number | null>(null); // 批次切换互斥。
const downloading = ref(false); // 模板下载状态不影响历史查看。
const busy = computed(() => phase.value === 'validating' || phase.value === 'importing' || switchingId.value !== null); // 上传和批次切换不可重叠。
const canImport = computed(() => phase.value === 'valid' || phase.value === 'failed'); // 预检通过或正式导入失败后允许再次确认。
function formatImportedAt(value: string): string { // 导入时间展示到分钟，解析失败则回退原文。
  const time = Date.parse(value);
  if (Number.isNaN(time)) return value;
  const date = new Date(time);
  const pad = (part: number): string => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
} // 结束导入时间格式化。
function changed(): void { // 输入变化使旧预检失效。
  if (busy.value) return; // 请求期间表单不可编辑。
  phase.value = 'idle'; // 新文件需要重新预检。
  result.value = null; // 旧错误不能挂在新文件上。
  message.value = ''; // 清理上轮反馈。
} // 结束表单状态重置。
async function inspectFile(file: File, revision: number, originalDate: string, originalEdit: number): Promise<void> {
  inspecting.value = true;
  const body = new FormData();
  body.append('workbook', file, file.name);
  try {
    const inspected = await apiRequest<{ as_of_date: string | null; issues: ApiIssue[] }>(
      '/api/import-batches/workbook/inspect', { method: 'POST', body }, 60000
    );
    if (revision !== fileRevision || workbook.value !== file) return;
    if (inspected.as_of_date) {
      if (dateRevision === originalEdit && asOfDate.value === originalDate && (!originalDate || originalDate === autoDate)) {
        asOfDate.value = inspected.as_of_date;
        autoDate = inspected.as_of_date;
        changed();
      }
      dateHint.value = asOfDate.value === inspected.as_of_date
        ? ''
        : `工作簿库存快照日期为 ${inspected.as_of_date}，请核对当前填写的日期`;
    } else {
      if (asOfDate.value === autoDate) asOfDate.value = '';
      autoDate = '';
      dateHint.value = inspected.issues.length
        ? `未能读取库存快照日期：${inspected.issues[0].message}`
        : '工作簿未提供库存快照日期，请手动选择数据基准日';
    }
  } catch (error) {
    if (revision === fileRevision && workbook.value === file) {
      if (asOfDate.value === autoDate) asOfDate.value = '';
      autoDate = '';
      dateHint.value = `读取日期失败：${explain(error)}；请手动填写`;
    }
  } finally {
    if (revision === fileRevision) inspecting.value = false;
  }
}
function editDate(): void {
  dateRevision += 1;
  autoDate = '';
  dateHint.value = '';
  changed();
}
function acceptFile(file: File | undefined): void { // 选择或拖放都进入同一验证路径。
  if (!file || busy.value) return; // 取消选择时保持原文件。
  if (asOfDate.value === autoDate) asOfDate.value = '';
  autoDate = '';
  workbook.value = file; // 正式上传前不改写工作簿。
  const revision = ++fileRevision;
  const originalDate = asOfDate.value;
  const originalEdit = dateRevision;
  dateHint.value = '';
  if (fileInput.value) fileInput.value.value = '';
  changed();
  if (/\.xlsx$/i.test(file.name) && file.size > 0 && file.size <= 8 * 1024 * 1024) {
    void inspectFile(file, revision, originalDate, originalEdit);
  }
} // 结束文件选择。
function choose(event: Event): void { // 原生 file 输入保证键盘可访问。
  acceptFile((event.target as HTMLInputElement).files?.[0]); // 单文件选择。
} // 结束选择处理。
function drop(event: DragEvent): void { // 拖放仅允许单个文件。
  event.preventDefault(); // 防止浏览器打开文件离开工作台。
  dragging.value = false; // 恢复落点外观。
  const files = event.dataTransfer?.files; // 取得浏览器实际文件列表。
  if (!files || files.length !== 1) {
    message.value = '请一次只上传一个 Excel 工作簿';
    return;
  } // 拒绝多文件但不清除已选文件。
  acceptFile(files[0]); // 后续校验与点击选择完全一致。
} // 结束拖放处理。
function removeFile(event: MouseEvent): void { // 用户可在不丢失批次输入的情况下移除已选择文件。
  event.stopPropagation(); // 不重新打开文件选择器。
  if (busy.value) return; // 请求进行时不改变上传内容。
  workbook.value = null; // 显示初始空态。
  fileRevision += 1;
  inspecting.value = false;
  dateHint.value = '';
  if (asOfDate.value === autoDate) asOfDate.value = '';
  autoDate = '';
  if (fileInput.value) fileInput.value.value = ''; // 允许重新选择同名工作簿。
  changed(); // 清除旧预检结果。
} // 结束移除操作。
function formError(): string | null { // 前端只校验显然错误，内容由后端判断。
  if (!name.value.trim() || name.value.length > 120) return '请填写不超过 120 字的批次名称'; // 与现有接口约束保持一致。
  if (!/^\d{4}-\d{2}-\d{2}$/.test(asOfDate.value)) return '请选择基准日'; // 日期有效性由服务端复检。
  if (!workbook.value) return '请选择一个 Excel 工作簿'; // 不生成假的演示文件。
  if (!/\.xlsx$/i.test(workbook.value.name)) return '请选择 .xlsx 格式的 Excel 工作簿'; // 当前仅支持 xlsx。
  if (workbook.value.size === 0) return '工作簿不能为空'; // 空文件需要说明。
  if (workbook.value.size > 8 * 1024 * 1024) return '工作簿不能超过 8 MiB'; // 限制与后端实现保持同步。
  return null; // 不自行判断四张表的业务关联。
} // 结束基础校验。
function payload(): FormData { // 预检与正式导入都上传当前实际文件。
  const body = new FormData(); // 浏览器自动填充 multipart 边界。
  body.append('name', name.value.trim()); // 批次名称。
  body.append('as_of_date', asOfDate.value); // 库存快照日期。
  body.append('workbook', workbook.value!, workbook.value!.name); // 新版仅提交工作簿，不发送旧版安全天数。
  return body; // 正式提交后端仍会重新验证内容。
} // 结束请求体。
function explain(error: unknown): string { // 只回显可理解的服务端反馈。
  return error instanceof ApiError ? error.message : '请求失败，请稍后重试'; // 同源请求层保持一致。
} // 结束错误说明。
function displayFile(file: string): string { // 将底层 CSV 键与页面工作表名称对应。
  if (file === 'workbook') return 'Excel 工作簿'; // 文件格式错误使用运营可理解的名称。
  if (file === 'batch') return '批次信息'; // 元数据错误与工作表错误分开。
  return sheets.find((sheet) => sheet.key === file || sheet.name === file)?.name ?? file; // 未识别字段保持原值以便排错。
} // 结束文件名映射。
const fieldNames: Record<string, string> = { // 运营错误列表显示 Excel 中文列名，接口键仍可供程序稳定判断。
  sku_code: 'SKU编号', style_code: '款式编号', style_name: '款式名称', color: '颜色', size: '尺码',
  supplier_code: '供应商编号', sale_status: '在售状态', start_sale_date: '开始在售日期', sale_date: '销售日期', sold_units: '销售件数',
  stockout: '当日断货', available_units: '可售库存', supplier_name: '供应商名称', lead_time_days: '补货交期天数',
  header: '表头', sheet: '工作表', row: '数据行', file: '文件'
}; // 结束字段词汇表。
function displayField(field: string): string {
  return fieldNames[field] ?? field;
} // 异常字段仍显示原值以便定位。
async function refreshHistory(): Promise<void> { // 历史列表与当前批次由后端恢复。
  loadingHistory.value = true; // 正在查询状态。
  historyError.value = ''; // 清除过期错误。
  try {
    await batch.load();
  } catch (error) {
    historyError.value = explain(error);
  } finally {
    loadingHistory.value = false;
  } // 网络故障时保留重试。
} // 结束历史刷新。
onMounted(() => {
  void refreshHistory();
}); // 首次加载真实历史数据。
async function validate(): Promise<void> { // 预检不入库。
  if (busy.value || inspecting.value) return; // 文件日期识别完成后再预检。
  const invalid = formError(); // 基本文件和元信息校验。
  if (invalid) {
    message.value = invalid;
    phase.value = 'invalid';
    return;
  } // 未上传时不触发服务端。
  phase.value = 'validating'; // 展示预检中。
  result.value = null; // 错误明细只属于本轮文件。
  message.value = ''; // 清理上轮状态。
  try { // 工作簿转换、五表关联与数据合法性均由后端处理。
    result.value = await apiRequest<Validation>(
      '/api/import-batches/workbook/validate',
      { method: 'POST', body: payload() },
      60000
    ); // 传入同一份工作簿。
    phase.value = result.value.valid ? 'valid' : 'invalid'; // 只有后端确认通过才允许导入。
    message.value = result.value.valid
      ? '检查通过，可以点击「确认导入」；当前尚未保存数据'
      : '发现需要修正的数据，请查看下方工作表和行号'; // 两步操作有清晰边界。
  } catch (error) { // 422 和网络错误均不代表导入成功。
    phase.value = 'invalid'; // 禁止跳过预检。
    if (error instanceof ApiError && error.details.length) {
      result.value = { valid: false, files: {}, issues: error.details };
    } // 文件级错误也展示。
    message.value = explain(error); // 保留已选文件以便修正。
  } // 结束请求。
} // 结束预检。
async function importWorkbook(): Promise<void> { // 正式导入由后端原子处理。
  if (busy.value || !canImport.value) return; // 初次需预检，正式导入失败允许重试。
  const invalid = formError(); // 正式提交前再检查基本输入。
  if (invalid) {
    message.value = invalid;
    return;
  } // 不发送无效请求。
  phase.value = 'importing'; // 不提前写成功。
  message.value = ''; // 清空本轮提示。
  try { // 只有服务端成功响应才切换当前批次。
    const imported = await apiRequest<{ batch_id: number; current_batch_id: number; files: Record<string, Summary> }>(
      '/api/import-batches/workbook',
      { method: 'POST', body: payload() },
      60000
    ); // 同一工作簿再次由服务器校验。
    batch.acceptCurrent(imported.current_batch_id); // 防止旧请求覆盖新批次指针。
    result.value = { valid: true, files: imported.files, issues: [] }; // 正式导入成功后清理旧错误。
    phase.value = 'success'; // 服务端已确认写入。
    message.value = ''; // 成功反馈与下一步操作合并展示。
    void refreshHistory(); // 从服务端更新名称和统计。
  } catch (error) { // 超时可能已经提交，必须核对历史。
    phase.value = 'failed'; // 不显示成功。
    if (error instanceof ApiError && error.details.length) {
      result.value = { valid: false, files: {}, issues: error.details };
    } // 不沿用旧预检统计。
    message.value = error instanceof ApiError && error.code === 'TIMEOUT'
      ? '导入请求超时，结果未知；先刷新历史批次核对后再重试'
      : explain(error); // 不谎称超时一定失败。
    if (error instanceof ApiError && error.code === 'TIMEOUT') void refreshHistory(); // 尽快核对后端状态。
  } // 结束请求。
} // 结束正式导入。
async function downloadTemplate(): Promise<void> { // 模板由后端产生，与上传表名完全一致。
  if (downloading.value) return; // 避免重复下载。
  downloading.value = true; // 展示下载进行中。
  try { // 下载前检查响应格式，错误 JSON 不作为 Excel 保存。
    const { blob, filename } = await apiBinaryRequest(
      '/api/import-batches/workbook/template',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    ); // 受保护的模板接口。
    const url = URL.createObjectURL(blob); // 浏览器通过真实二进制响应生成临时链接。
    const anchor = document.createElement('a'); // 文件名来自服务器安全化响应头。
    anchor.href = url; // 不涉及火山引擎地址。
    anchor.download = filename; // 使用安全文件名。
    anchor.click(); // 用户点击按钮后立即保存。
    setTimeout(() => URL.revokeObjectURL(url), 1000); // 下载开始后释放临时链接。
  } catch (error) {
    message.value = explain(error);
  } finally {
    downloading.value = false;
  } // 下载失败仍保留用户填写的信息。
} // 结束模板下载。
async function switchBatch(id: number): Promise<void> { // 历史批次切换沿用原子接口。
  if (busy.value || id === batch.currentId) return; // 已选批次不重复提交。
  switchingId.value = id; // 切换时互斥操作。
  historyError.value = ''; // 清除过期错误。
  try {
    await batch.switchTo(id);
    await router.replace('/workspace');
  } catch (error) { // 服务端确认后才退出旧详情。
    if (error instanceof ApiError && error.code === 'TIMEOUT') { // 超时不代表切换失败。
      await refreshHistory(); // 重新核对服务端当前批次。
      if (batch.currentId === id) await router.replace('/workspace'); // 已切换则离开旧路由。
      if (!historyError.value) {
        historyError.value = '切换请求超时，已刷新当前批次，请核对后再操作';
      } // 提示用户核对。
    } else {
      historyError.value = explain(error);
    } // 明确失败允许重试。
  } finally {
    switchingId.value = null;
  } // 清理切换状态。
} // 结束历史切换。
</script>
<template> <!-- 单文件大落点和近期批次记录组成清晰的运营导入流程。 -->
  <div class="imports-page"> <!-- 页面容器受统一内容最大宽度约束。 -->
    <header class="imports-heading"> <!-- 页头标题样式对齐补货工作台。 -->
      <div class="workspace-head-copy">
        <h1>导入补货数据</h1> <!-- 以业务动作命名页面。 -->
        <p class="muted">一份工作簿，形成一份可追溯的补货快照。</p> <!-- 概述实际结果。 -->
      </div>
      <ol class="imports-flow" aria-label="导入流程"> <!-- 在页头展示操作步骤，替代当前批次提示。 -->
        <li v-for="(step, index) in flowSteps" :key="step">
          <span class="imports-flow-index" aria-hidden="true">{{ index + 1 }}</span>
          <span>{{ step }}</span>
          <ArrowRight v-if="index < flowSteps.length - 1" class="imports-flow-arrow" :size="14" aria-hidden="true" />
        </li>
      </ol>
    </header> <!-- 结束页首。 -->

    <section class="workspace-card imports-upload-card" aria-labelledby="upload-title"> <!-- 上传主面板复用工作台卡片轮廓。 -->
      <div class="imports-panel-head"> <!-- 操作标题与模板入口并列。 -->
        <div>
          <p class="imports-step">01 / 上传数据</p>
          <h2 id="upload-title">补货数据工作簿</h2>
          <p class="muted">一次上传包含商品、销售、库存及供应商交期，无需拆分文件。</p>
        </div> <!-- 用户不必逐个上传四文件。 -->
        <ElButton class="imports-template-btn" :loading="downloading" :disabled="downloading" @click="downloadTemplate">
          <Download :size="17" aria-hidden="true" />下载 Excel 模板
        </ElButton> <!-- 下载后可在本地编辑。 -->
      </div> <!-- 结束上传标题。 -->

      <input
        id="workbook-file"
        ref="fileInput"
        class="imports-file-input"
        :disabled="busy"
        type="file"
        accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        aria-label="选择 Excel 工作簿"
        @change="choose"
      /> <!-- 隐形但可访问的文件选择控件。 -->

      <div
        class="imports-dropzone"
        :class="{ 'is-dragging': dragging, 'has-file': workbook }"
        role="button"
        tabindex="0"
        :aria-disabled="busy"
        aria-label="选择或拖入一个 Excel 工作簿"
        @click="!busy && fileInput?.click()"
        @keydown.enter.prevent="!busy && fileInput?.click()"
        @keydown.space.prevent="!busy && fileInput?.click()"
        @dragover.prevent="dragging = !busy"
        @dragleave.prevent="dragging = false"
        @drop="drop"
      > <!-- 点击与拖拽都选择同一文件。 -->
        <span class="imports-upload-icon" aria-hidden="true">
          <FileSpreadsheet :size="34" :stroke-width="1.6" class="imports-upload-sheet" />
          <span class="imports-upload-badge"><CloudUpload :size="16" :stroke-width="2" /></span>
        </span> <!-- 文档图标叠上传云标记，对应参考图一。 -->
        <strong>{{ workbook ? workbook.name : '点击或拖入 Excel 工作簿' }}</strong> <!-- 文件名来自真实选择。 -->
        <span class="muted">
          {{
            workbook
              ? `${(workbook.size / 1024).toFixed(0)} KB · 点击可更换文件`
              : '选择一份工作簿，系统会在正式入库前先做数据检查'
          }}
        </span> <!-- 空态提示检查流程，已选态只展示真实文件信息。 -->
        <div class="imports-drop-tags">
          <span>仅支持 .xlsx</span>
          <span>最多 8 MiB</span>
          <span>单个文件</span>
        </div> <!-- 约束标签与图一对齐。 -->
      </div> <!-- 结束大尺寸上传区。 -->

      <button v-if="workbook" class="imports-remove-file" type="button" :disabled="busy" @click="removeFile">
        <X :size="14" aria-hidden="true" />移除文件
      </button> <!-- 与上传落点并列，避免嵌套交互控件。 -->

      <div class="imports-sheets"> <!-- 让用户知道模板包含哪些业务信息。 -->
        <span class="imports-sheets-label">工作簿内包含</span> <!-- 减少技术字段的首屏密度。 -->
        <span v-for="sheet in sheets" :key="sheet.key" class="imports-sheet" :title="sheet.purpose">{{ sheet.name }}</span>
      </div> <!-- 结束工作表说明。 -->

      <div class="imports-fields"> <!-- 批次元数据沿用工作台筛选字段风格。 -->
        <div class="workspace-filter-field imports-field">
          <label for="import-name">批次名称</label>
          <input
            id="import-name"
            v-model="name"
            :disabled="busy"
            type="text"
            maxlength="120"
            placeholder="例如：2026-11-19 在售款盘点"
            @input="changed"
          />
        </div> <!-- 名称由用户自己填写；原生输入避免 Element 双层边框。 -->
        <div class="workspace-filter-field imports-field">
          <div class="imports-field-label">
            <label for="import-date">数据基准日</label>
            <ElPopover popper-class="imports-help-popover" placement="top" :width="280" trigger="click">
              <div class="imports-help-content">
                <strong>日期怎么填？</strong>
                <p>填写工作簿中库存快照对应的营业结束日期，不是上传文件的日期。系统以这一天为截止统计此前 14 天（含当天）的销售数据，并从该日开始推演到货前缺货风险与交期加备货天数的需求。</p>
                <p>例如工作簿的「批次信息」工作表填写 2026-11-19；没有该工作表时须手动填写。</p>
              </div>
              <template #reference>
                <button type="button" class="imports-help" aria-label="查看日期填写说明">
                  <CircleHelp :size="16" aria-hidden="true" />
                </button>
              </template>
            </ElPopover>
          </div>
          <input id="import-date" v-model="asOfDate" :disabled="busy" type="date" @input="editDate" @change="editDate" />
          <p v-if="inspecting" class="muted imports-date-hint" role="status">正在读取工作簿的库存快照日期…</p>
          <p v-else-if="dateHint" class="muted imports-date-hint" role="status">{{ dateHint }}</p>
        </div> <!-- 日期对应库存快照而非打开页面的当天。 -->
      </div> <!-- 新版导入只有批次名称和日结库存快照日期。 -->

      <div class="imports-actions"> <!-- 检查与确认并排，右侧保留操作边界说明。 -->
        <ElButton class="imports-check-btn" :disabled="busy || inspecting" :loading="phase === 'validating'" @click="validate">
          <Search :size="16" aria-hidden="true" />&nbsp;检查数据
        </ElButton> <!-- 请求无副作用预检。 -->
        <ElButton
          class="imports-confirm-btn"
          type="primary"
          :disabled="busy || inspecting || !canImport"
          :loading="phase === 'importing'"
          @click="importWorkbook"
        >
          确认导入&nbsp;<ArrowRight :size="16" aria-hidden="true" />
        </ElButton> <!-- 预检通过才允许首次正式导入。 -->
        <p class="imports-actions-hint">检查通过后才可正式导入；导入以服务端写入结果为准</p>
      </div> <!-- 结束操作按钮。 -->

      <p
        v-if="message"
        :class="phase === 'valid' || phase === 'success' ? 'imports-positive' : 'login-error'"
        role="status"
      >
        <CheckCircle2 v-if="phase === 'valid' || phase === 'success'" :size="18" aria-hidden="true" />
        <AlertCircle v-else :size="18" aria-hidden="true" />
        {{ message }}
      </p> <!-- 用文字和图标共同表达结果。 -->

      <div v-if="phase === 'success'" class="imports-next" role="status">
        <div>
          <strong>已经成功导入，下一步查看补货风险</strong>
          <p>到工作台查看各尺码的断货风险；数据足够时会按供应商交期加备货天数生成参考补货量，供人工确认或调整。</p>
        </div>
        <RouterLink to="/workspace" class="imports-next-link">
          前往补货工作台<ArrowRight :size="16" aria-hidden="true" />
        </RouterLink>
      </div> <!-- 正式导入后给运营一个明确的下一步。 -->

      <div v-if="result && (phase === 'invalid' || phase === 'failed') && result.issues.length" class="imports-result"> <!-- 校验或导入失败时展示定位详情。 -->
        <h3>需要修正</h3>
        <div class="table-wrap imports-result-table">
          <table class="workspace-table">
            <thead>
              <tr>
                <th scope="col">工作表</th>
                <th scope="col">行号</th>
                <th scope="col">字段</th>
                <th scope="col">原因</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(issue, index) in result.issues" :key="index">
                <td>{{ displayFile(issue.file) }}</td>
                <td>{{ issue.row || '工作表' }}</td>
                <td>{{ displayField(issue.field) }}</td>
                <td>{{ issue.message }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div> <!-- 错误时保留工作表、行号和原因供修正。 -->
    </section> <!-- 结束导入主面板。 -->

    <section class="workspace-card imports-history-card" aria-labelledby="history-title"> <!-- 已导入批次列表复用工作台卡片与表格样式。 -->
      <header class="workspace-card-head imports-history-head">
        <div>
          <p class="imports-step">02 / 已导入数据</p>
          <h2 id="history-title">最近批次</h2>
          <p class="workspace-card-meta">共 {{ batch.items.length }} 个批次 · 切换后工作台将同步到所选快照</p>
        </div>
        <ElButton class="imports-refresh-btn" :disabled="busy || loadingHistory" @click="refreshHistory">
          <RefreshCw :size="15" aria-hidden="true" />&nbsp;刷新记录
        </ElButton>
      </header> <!-- 与上传流程相邻但不混淆。 -->

      <p v-if="historyError" class="login-error imports-history-msg" role="alert">{{ historyError }}</p> <!-- 保留重试入口。 -->
      <p v-if="loadingHistory" class="imports-history-msg" role="status">正在读取批次…</p> <!-- 不把加载当无数据。 -->
      <div v-else-if="!batch.items.length" class="workspace-empty-state">
        <p class="muted">还没有已导入的批次。完成上方导入后，这里会显示可切换的快照。</p>
      </div> <!-- 空状态包含下一步。 -->
      <template v-else>
        <div class="table-wrap workspace-table-wrap imports-history-table-wrap">
          <table class="workspace-table">
            <thead>
              <tr>
                <th scope="col" class="sku-col-item">批次名称</th>
                <th scope="col" class="sku-col-center">基准日</th>
                <th scope="col" class="sku-col-center">导入时间</th>
                <th scope="col" class="sku-col-num">SKU 数</th>
                <th scope="col" class="sku-col-center">状态</th>
                <th scope="col" class="sku-col-action">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in batch.items" :key="item.id">
                <th scope="row" class="sku-col-item">
                  <div class="sku-name">{{ item.name }}</div>
                  <div class="sku-meta">BATCH #{{ String(item.id).padStart(4, '0') }}</div>
                </th>
                <td class="sku-col-center">
                  <span class="sku-num">{{ item.as_of_date }}</span>
                </td>
                <td class="sku-col-center">
                  <span class="sku-meta">{{ formatImportedAt(item.imported_at) }}</span>
                </td>
                <td class="sku-col-num">
                  <span class="sku-num">{{ item.sku_count }}</span>
                  <span class="sku-unit"> 个</span>
                </td>
                <td class="sku-col-center">
                  <span
                    v-if="item.id === batch.currentId"
                    class="workspace-badge sku-risk-badge workspace-badge--success"
                  >
                    <CheckCircle2 :size="13" aria-hidden="true" />
                    <span>当前批次</span>
                  </span>
                  <span v-else class="sku-review-status">
                    <span class="sku-review-dot sku-review-dot--pending" aria-hidden="true"></span>
                    <span>历史快照</span>
                  </span>
                </td>
                <td class="sku-col-action">
                  <span v-if="item.id === batch.currentId" class="imports-current-label">使用中</span>
                  <button
                    v-else
                    type="button"
                    class="sku-detail-link imports-switch-link"
                    :disabled="busy"
                    @click="switchBatch(item.id)"
                  >
                    <span>{{ switchingId === item.id ? '切换中…' : '切换并查看' }}</span>
                    <ArrowRight :size="14" aria-hidden="true" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div> <!-- 切换只更新指针，旧历史不被覆盖。 -->
        <nav class="workspace-pager workspace-card-pager imports-history-pager" aria-label="批次列表摘要">
          <span>显示 1–{{ batch.items.length }} 条，共 {{ batch.items.length }} 条</span>
          <div class="workspace-pager-nav">
            <span class="workspace-pager-current">1</span>
          </div>
          <span class="workspace-pager-size">全部批次</span>
        </nav>
      </template>
    </section> <!-- 结束历史区。 -->
  </div> <!-- 结束页面。 -->
</template>
