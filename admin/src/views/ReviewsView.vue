<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { RefreshCw } from '@lucide/vue';
import { ApiError, apiFileRequest, apiPageRequest } from '../api/client';
import { useBatchStore } from '../stores/batches';
import {
  REVIEW_ACTIONS,
  REVIEW_PAGE_SIZE,
  type ReviewRow,
  type ReviewSearchPayload
} from '../types/reviews';
import ReviewStatsBar from '../components/reviews/ReviewStatsBar.vue';
import ReviewFilterCard from '../components/reviews/ReviewFilterCard.vue';
import ReviewTableCard from '../components/reviews/ReviewTableCard.vue';

const route = useRoute();
const router = useRouter();
const batches = useBatchStore();

const rows = ref<ReviewRow[]>([]);
const total = ref(0);
const loading = ref(false);
const restoring = ref(true);
const batchReady = ref(false);
const error = ref('');
const exportError = ref('');
const exporting = ref(false);

// 请求代际保护：切换筛选、翻页或离开页面时自动丢弃迟到响应。
let generation = 0;
let exportGeneration = 0;

function readQueryValue(key: string): string {
  const raw = route.query[key];
  return typeof raw === 'string' ? raw : '';
}

// 未显式指定批次时默认查询服务端当前批次，避免误查跨批次历史记录。
const batchChoice = computed(() => {
  const candidate = readQueryValue('batch');
  if (candidate === 'all' || batches.items.some((item) => String(item.id) === candidate)) {
    return candidate;
  }
  return batches.currentId === null ? 'all' : String(batches.currentId);
});

const batchId = computed(() => (batchChoice.value === 'all' ? null : Number(batchChoice.value)));

const sku = computed(() => readQueryValue('sku').slice(0, 80));

const action = computed(
  () => REVIEW_ACTIONS.find((item) => item.value === readQueryValue('action'))?.value ?? ''
);

// 日期控件和手工修改的 URL 参数都须校验为真实日历日期，防止溢出到下个月。
function isValidDay(day: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return false;
  const date = new Date(`${day}T00:00:00`);
  if (Number.isNaN(date.getTime())) return false;
  const formatted =
    `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-` +
    `${String(date.getDate()).padStart(2, '0')}`;
  return formatted === day;
}

const start = computed(() => (isValidDay(readQueryValue('start')) ? readQueryValue('start') : ''));

const end = computed(() => (isValidDay(readQueryValue('end')) ? readQueryValue('end') : ''));

const page = computed(() => {
  const candidate = Number(readQueryValue('page'));
  return Number.isSafeInteger(candidate) && candidate > 0 ? candidate : 1;
});

const maxPage = computed(() => Math.max(1, Math.ceil(total.value / REVIEW_PAGE_SIZE)));

const hasFilters = computed(() =>
  Boolean(
    sku.value ||
      action.value ||
      start.value ||
      end.value ||
      readQueryValue('batch') === 'all' ||
      (readQueryValue('batch') && Number(readQueryValue('batch')) !== batches.currentId)
  )
);

const scopeNote = computed(() => {
  if (sku.value || action.value || start.value || end.value) return '当前筛选范围';
  if (batchChoice.value === 'all') return '全部历史批次';
  if (batches.currentId !== null && batchId.value === batches.currentId) return '默认当前批次';
  return '指定历史批次';
});

const exportDisabled = computed(
  () => exporting.value || loading.value || restoring.value || !batchReady.value || Boolean(error.value)
);

function updateQuery(changes: Record<string, string | number | undefined>): void {
  const query = { ...route.query, ...changes };
  for (const [key, item] of Object.entries(query)) {
    if (item === '' || item === undefined || (key === 'page' && item === 1)) {
      delete query[key];
    }
  }
  void router.push({ name: 'reviews', query });
}

function clearFilters(): void {
  updateQuery({
    batch: undefined,
    sku: undefined,
    action: undefined,
    start: undefined,
    end: undefined,
    page: undefined
  });
}

function removeFilter(field: 'sku' | 'action' | 'date'): void {
  if (field === 'sku') {
    updateQuery({ sku: undefined, page: undefined });
    return;
  }
  if (field === 'action') {
    updateQuery({ action: undefined, page: undefined });
    return;
  }
  updateQuery({ start: undefined, end: undefined, page: undefined });
}

function submitSearch(payload: ReviewSearchPayload): void {
  if (payload.start && payload.end && payload.start > payload.end) {
    error.value = '结束日期不能早于开始日期';
    return;
  }
  error.value = '';
  updateQuery({
    sku: payload.sku.slice(0, 80),
    start: payload.start,
    end: payload.end,
    page: undefined
  });
}

// 列表查询与 CSV 导出共用同一套服务端过滤参数，不在前端裁剪本地记录。
function buildFilterParams(): URLSearchParams {
  const params = new URLSearchParams();
  if (batchId.value !== null) params.set('batch_id', String(batchId.value));
  if (sku.value) params.set('sku_code', sku.value);
  if (action.value) params.set('action', action.value);
  if (start.value) params.set('start_at', new Date(`${start.value}T00:00:00`).toISOString());
  if (end.value) params.set('end_at', new Date(`${end.value}T23:59:59.999`).toISOString());
  return params;
}

async function loadRows(): Promise<void> {
  const version = ++generation;
  rows.value = [];
  total.value = 0;
  if (restoring.value || !batchReady.value) return;
  error.value = '';
  loading.value = true;
  try {
    const params = buildFilterParams();
    params.set('page', String(page.value));
    params.set('page_size', String(REVIEW_PAGE_SIZE));
    const result = await apiPageRequest<{ items: ReviewRow[] }>(`/api/reviews?${params.toString()}`);
    if (version !== generation) return;
    if (!Array.isArray(result.data.items)) {
      throw new ApiError(200, 'INVALID_RESPONSE', '复核记录格式不正确，请重试', null);
    }
    rows.value = result.data.items;
    total.value = result.total;
  } catch (cause) {
    if (version === generation) {
      error.value = cause instanceof ApiError ? cause.message : '复核记录加载失败，请重试';
    }
  } finally {
    if (version === generation) loading.value = false;
  }
}

async function restore(): Promise<void> {
  restoring.value = true;
  error.value = '';
  generation += 1;
  batchReady.value = false;
  try {
    await batches.load();
    batchReady.value = true;
    restoring.value = false;
    await loadRows();
  } catch (cause) {
    restoring.value = false;
    error.value = cause instanceof ApiError ? cause.message : '批次加载失败，请重试';
  }
}

/*
 * 导出复核记录 CSV 流程：
 * 1. 与列表共用完全一致的筛选条件，但不携带 page/page_size 参数
 * 2. 校验后端真实附件响应后再创建临时下载链接
 * 3. 若中途切换页面或筛选，丢弃过期导出结果
 */
async function download(): Promise<void> {
  if (exportDisabled.value) return;
  const version = ++exportGeneration;
  exporting.value = true;
  exportError.value = '';
  try {
    const query = buildFilterParams().toString();
    const file = await apiFileRequest(`/api/reviews/export${query ? `?${query}` : ''}`);
    if (version !== exportGeneration) return;
    const url = URL.createObjectURL(file.blob);
    try {
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = file.filename;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
    } finally {
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  } catch (cause) {
    if (version === exportGeneration) {
      exportError.value = cause instanceof ApiError ? cause.message : '导出失败，请重试';
    }
  } finally {
    if (version === exportGeneration) exporting.value = false;
  }
}

function handleRetry(): void {
  void (batchReady.value ? loadRows() : restore());
}

watch(
  () => [route.fullPath, batches.currentId],
  () => {
    exportGeneration += 1;
    exporting.value = false;
    exportError.value = '';
    void loadRows();
  },
  { flush: 'sync' }
);

onMounted(() => {
  void restore();
});

onUnmounted(() => {
  generation += 1;
  exportGeneration += 1;
});
</script>

<template>
  <section class="workspace-panel reviews-page" aria-labelledby="reviews-title">
    <header class="reviews-head">
      <div class="reviews-head-copy">
        <p class="reviews-crumb">决策中心 <span>/</span> <span>复核记录</span></p>
        <h1 id="reviews-title">复核记录</h1>
        <p class="muted">查看已保存的人工复核结果；导出文件仅包含复核记录，不代表采购下单。</p>
      </div>
      <div class="reviews-head-actions">
        <button
          type="button"
          class="reviews-refresh-btn"
          :disabled="restoring || loading"
          @click="handleRetry"
        >
          <refresh-cw
            :size="15"
            :class="{ 'is-spinning': restoring || loading }"
            aria-hidden="true"
          />
          <span>刷新列表</span>
        </button>
      </div>
    </header>

    <div class="reviews-stack">
      <review-stats-bar
        :rows="rows"
        :total="total"
        :page="page"
        :loading="restoring || loading"
        :has-error="Boolean(error)"
        :scope-note="scopeNote"
      />

      <review-filter-card
        :form-key="route.fullPath"
        :batches="batches.items"
        :current-batch-id="batches.currentId"
        :batch-choice="batchChoice"
        :batch-disabled="restoring || !batchReady"
        :sku="sku"
        :action="action"
        :start="start"
        :end="end"
        :has-filters="hasFilters"
        :exporting="exporting"
        :export-disabled="exportDisabled"
        :export-error="exportError"
        @change-batch="updateQuery({ batch: $event, page: undefined })"
        @change-action="updateQuery({ action: $event, page: undefined })"
        @submit-search="submitSearch"
        @clear-filters="clearFilters"
        @remove-filter="removeFilter"
        @download="download"
      />

      <review-table-card
        :rows="rows"
        :total="total"
        :page="page"
        :max-page="maxPage"
        :page-size="REVIEW_PAGE_SIZE"
        :loading="loading"
        :restoring="restoring"
        :error="error"
        :has-filters="hasFilters"
        :batches="batches.items"
        :current-batch-id="batches.currentId"
        :return-path="route.fullPath"
        @retry="handleRetry"
        @clear-filters="clearFilters"
        @go-page="updateQuery({ page: $event })"
      />
    </div>

    <p class="reviews-footnote">
      复核记录仅代表人工决策结果，不等于采购下单；导出按当前筛选返回全部匹配记录，不受分页限制。
    </p>
  </section>
</template>

<style scoped>
.reviews-page {
  min-width: 0;
}

.reviews-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
  margin-bottom: 18px;
}

.reviews-head-copy {
  min-width: 0;
}

.reviews-crumb {
  margin: 0 0 6px;
  color: #72887d;
  font-size: 12.5px;
}

.reviews-crumb span {
  color: var(--text-secondary);
}

.reviews-head-copy h1 {
  margin: 0;
  font-size: clamp(1.5rem, 2.4vw, 1.85rem);
  line-height: 1.25;
}

.reviews-head-copy .muted {
  margin: 6px 0 0;
  font-size: 13px;
}

.reviews-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

button.reviews-refresh-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 38px;
  padding: 0 15px;
  border: 1px solid #d5e2da;
  border-radius: 10px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
}

button.reviews-refresh-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-800);
}

button.reviews-refresh-btn:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  cursor: not-allowed;
}

.reviews-stack {
  display: grid;
  gap: 16px;
}

.reviews-footnote {
  margin: 16px 2px 0;
  color: #72887d;
  font-size: 12px;
  line-height: 1.6;
}

.is-spinning {
  animation: reviews-head-spin 1.1s linear infinite;
}

@keyframes reviews-head-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 600px) {
  .reviews-head {
    align-items: flex-start;
  }
}

@media (prefers-reduced-motion: reduce) {
  .is-spinning {
    animation: none;
  }
}
</style>
