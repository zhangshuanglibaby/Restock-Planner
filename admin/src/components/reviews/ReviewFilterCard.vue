<script setup lang="ts">
import { computed } from 'vue';
import {
  AlertCircle,
  Download,
  Info,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Tag,
  X
} from '@lucide/vue';
import type { ImportBatch } from '../../stores/batches';
import {
  REVIEW_ACTIONS,
  getReviewActionLabel,
  type ReviewSearchPayload
} from '../../types/reviews';

interface Props {
  formKey: string;
  batches: ImportBatch[];
  currentBatchId: number | null;
  batchChoice: string;
  batchDisabled: boolean;
  sku: string;
  action: string;
  start: string;
  end: string;
  hasFilters: boolean;
  exporting: boolean;
  exportDisabled: boolean;
  exportError: string;
}

const props = withDefaults(defineProps<Props>(), {
  formKey: '',
  batches: () => [],
  currentBatchId: null,
  batchChoice: 'all',
  batchDisabled: false,
  sku: '',
  action: '',
  start: '',
  end: '',
  hasFilters: false,
  exporting: false,
  exportDisabled: false,
  exportError: ''
});

const emit = defineEmits<{
  (e: 'change-batch', value: string): void;
  (e: 'change-action', value: string): void;
  (e: 'submit-search', payload: ReviewSearchPayload): void;
  (e: 'clear-filters'): void;
  (e: 'remove-filter', field: 'sku' | 'action' | 'date'): void;
  (e: 'download'): void;
}>();

const batchChipLabel = computed(() => {
  if (props.batchChoice === 'all') return '全部批次';
  const id = Number(props.batchChoice);
  if (props.currentBatchId !== null && id === props.currentBatchId) {
    return '当前批次';
  }
  const matched = props.batches.find((item) => item.id === id);
  return matched ? `${matched.name} (#${matched.id})` : `批次 #${props.batchChoice}`;
});

const dateRangeLabel = computed(() => {
  if (props.start && props.end) return `${props.start} 至 ${props.end}`;
  if (props.start) return `${props.start} 起`;
  if (props.end) return `截至 ${props.end}`;
  return '';
});

// 统计当前生效的筛选条件数（不含默认当前批次），便于运营快速核对范围。
const activeFilterCount = computed(() => {
  let count = 0;
  const isDefaultCurrent =
    props.currentBatchId !== null && props.batchChoice === String(props.currentBatchId);
  if (props.batchChoice === 'all' && props.currentBatchId !== null) count += 1;
  else if (!isDefaultCurrent && props.batchChoice !== 'all') count += 1;
  if (props.sku) count += 1;
  if (props.action) count += 1;
  if (props.start || props.end) count += 1;
  return count;
});

const hasExtraChips = computed(() => Boolean(props.sku || props.action || props.start || props.end));

function handleBatchChange(event: Event): void {
  emit('change-batch', (event.target as HTMLSelectElement).value);
}

function handleActionChange(event: Event): void {
  emit('change-action', (event.target as HTMLSelectElement).value);
}

// 文本及日期草稿仅在点击搜索后提交，避免输入中途打断查询。
function handleSubmit(event: Event): void {
  const form = event.currentTarget as HTMLFormElement;
  const getValue = (key: string): string =>
    (form.elements.namedItem(key) as HTMLInputElement).value.trim();
  emit('submit-search', {
    sku: getValue('sku').slice(0, 80),
    start: getValue('start'),
    end: getValue('end')
  });
}
</script>

<template>
  <section class="workspace-card rev-filter-card" aria-labelledby="reviews-filter-title">
    <header class="rev-filter-head">
      <div class="rev-filter-title-wrap">
        <span class="rev-filter-icon" aria-hidden="true">
          <sliders-horizontal :size="17" />
        </span>
        <div>
          <h2 id="reviews-filter-title">筛选条件</h2>
          <p class="rev-filter-sub">
            SKU 为精确匹配；批次与处理结果选择后立即生效，日期与 SKU 点击搜索后生效
          </p>
        </div>
      </div>

      <div class="rev-filter-head-right">
        <span class="rev-filter-count">
          已启用 <strong>{{ activeFilterCount }}</strong> 个条件
        </span>
        <button
          v-if="hasFilters"
          type="button"
          class="rev-clear-link"
          @click="emit('clear-filters')"
        >
          <rotate-ccw :size="13" aria-hidden="true" />
          <span>清除条件</span>
        </button>
      </div>
    </header>

    <form :key="formKey" class="rev-filter-form" @submit.prevent="handleSubmit">
      <div class="rev-filter-row rev-filter-row--top">
        <div class="rev-field">
          <label for="reviews-batch-select">批次</label>
          <select
            id="reviews-batch-select"
            aria-label="批次"
            :value="batchChoice"
            :disabled="batchDisabled"
            @change="handleBatchChange"
          >
            <option value="all">全部批次</option>
            <option v-for="batch in batches" :key="batch.id" :value="batch.id">
              {{ batch.name }} · {{ batch.as_of_date
              }}{{ batch.id === currentBatchId ? '（当前）' : '' }}
            </option>
          </select>
        </div>

        <div class="rev-field">
          <div class="rev-field-label-row">
            <label for="reviews-sku-input">SKU</label>
            <span class="rev-exact-tag">精确匹配</span>
          </div>
          <div class="rev-input-box">
            <tag class="rev-input-icon" :size="15" aria-hidden="true" />
            <input
              id="reviews-sku-input"
              name="sku"
              aria-label="SKU"
              maxlength="80"
              :value="sku"
              placeholder="输入完整 SKU"
            />
          </div>
        </div>

        <div class="rev-field">
          <label for="reviews-action-select">处理结果</label>
          <select
            id="reviews-action-select"
            aria-label="处理结果"
            :value="action"
            @change="handleActionChange"
          >
            <option value="">全部结果</option>
            <option v-for="item in REVIEW_ACTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </div>
      </div>

      <div class="rev-filter-row rev-filter-row--bottom">
        <div class="rev-field rev-field--date-range">
          <span class="rev-field-heading">复核时间范围</span>
          <div class="rev-date-range">
            <input
              name="start"
              aria-label="开始日期"
              type="date"
              :value="start"
            />
            <span class="rev-date-sep" aria-hidden="true">–</span>
            <input
              name="end"
              aria-label="结束日期"
              type="date"
              :value="end"
            />
          </div>
        </div>

        <button type="submit" class="rev-search-btn">
          <search :size="15" aria-hidden="true" />
          <span>搜索</span>
        </button>
      </div>
    </form>

    <div class="rev-active-bar" aria-label="当前生效条件">
      <span class="rev-active-label">当前条件</span>
      <span class="rev-chip rev-chip--batch">批次：{{ batchChipLabel }}</span>

      <span v-if="sku" class="rev-chip rev-chip--extra">
        <span>SKU：{{ sku }}</span>
        <button
          type="button"
          class="rev-chip-close"
          aria-label="移除 SKU 筛选"
          @click="emit('remove-filter', 'sku')"
        >
          <x :size="12" aria-hidden="true" />
        </button>
      </span>

      <span v-if="action" class="rev-chip rev-chip--extra">
        <span>结果：{{ getReviewActionLabel(action) }}</span>
        <button
          type="button"
          class="rev-chip-close"
          aria-label="移除处理结果筛选"
          @click="emit('remove-filter', 'action')"
        >
          <x :size="12" aria-hidden="true" />
        </button>
      </span>

      <span v-if="dateRangeLabel" class="rev-chip rev-chip--extra">
        <span>时间：{{ dateRangeLabel }}</span>
        <button
          type="button"
          class="rev-chip-close"
          aria-label="移除时间范围筛选"
          @click="emit('remove-filter', 'date')"
        >
          <x :size="12" aria-hidden="true" />
        </button>
      </span>

      <span v-if="!hasExtraChips" class="rev-active-hint">
        <info :size="14" aria-hidden="true" />
        <span>
          {{
            batchChoice === 'all'
              ? '未设置附加条件，展示全部历史批次的复核记录'
              : '未设置附加条件，展示所选批次的全部复核记录'
          }}
        </span>
      </span>
    </div>

    <div class="rev-export-bar">
      <div class="rev-export-copy">
        <download :size="15" class="rev-export-icon" aria-hidden="true" />
        <span>导出按当前筛选返回全部匹配记录，不受分页页码限制；文件仅包含复核记录。</span>
      </div>
      <button
        type="button"
        class="rev-export-btn"
        :disabled="exportDisabled"
        @click="emit('download')"
      >
        <download :size="15" aria-hidden="true" />
        <span>{{ exporting ? '正在导出…' : '导出复核结果' }}</span>
      </button>
    </div>

    <div v-if="exportError" class="rev-export-error" role="alert">
      <div class="rev-export-error-copy">
        <alert-circle :size="15" aria-hidden="true" />
        <span>导出失败：{{ exportError }}</span>
      </div>
      <button type="button" class="rev-retry-btn" @click="emit('download')">重试导出</button>
    </div>
  </section>
</template>

<style scoped>
.rev-filter-card {
  min-width: 0;
}

.rev-filter-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 18px 22px 14px;
}

.rev-filter-title-wrap {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}

.rev-filter-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 30px;
  height: 30px;
  margin-top: 1px;
  border: 1px solid #d8ebe1;
  border-radius: 8px;
  background: #f2fbf6;
  color: var(--brand-700);
}

.rev-filter-head h2 {
  margin: 0;
  color: var(--text-primary);
  font-size: 15.5px;
  font-weight: 700;
  line-height: 1.35;
}

.rev-filter-sub {
  margin: 3px 0 0;
  color: #6b8075;
  font-size: 12px;
  line-height: 1.45;
}

.rev-filter-head-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.rev-filter-count {
  color: #6b8075;
  font-size: 12.5px;
}

.rev-filter-count strong {
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

button.rev-clear-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 4px 10px;
  border: 1px solid #d5e2da;
  border-radius: 8px;
  background: #f7faf8;
  color: var(--brand-700);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

button.rev-clear-link:hover {
  border-color: var(--brand-600);
  background: #edf8f2;
  color: var(--brand-800);
}

.rev-filter-form {
  display: grid;
  gap: 14px;
  padding: 0 22px 16px;
}

.rev-filter-row--top {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.rev-filter-row--bottom {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px;
}

.rev-field {
  display: grid;
  gap: 6px;
  min-width: 0;
}

.rev-field label,
.rev-field-heading {
  color: var(--text-secondary);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.3;
}

.rev-field-label-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.rev-exact-tag {
  padding: 1px 6px;
  border: 1px solid #dce7e1;
  border-radius: 5px;
  background: #f4f7f5;
  color: #6b8075;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
}

.rev-field select,
.rev-date-range input {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  min-height: 40px;
  padding: 6px 12px;
  border: 1px solid #d5e2da;
  border-radius: 10px;
  background-color: var(--surface);
  color: var(--text-primary);
  font-size: 13px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

/* 为自定义下拉箭头预留右侧空间，避免选项文字与箭头重叠 */
.rev-field select {
  padding-right: 36px;
}

.rev-field select:hover:not(:disabled),
.rev-date-range input:hover {
  border-color: #9fb9aa;
}

.rev-field select:focus-visible,
.rev-date-range input:focus-visible {
  outline: none;
  border-color: var(--brand-600);
  box-shadow: 0 0 0 3px rgb(3 178 103 / 14%);
}

.rev-field select:disabled {
  background-color: var(--disabled-bg);
  color: var(--text-disabled);
  cursor: not-allowed;
}

.rev-input-box {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 40px;
  padding: 0 12px;
  border: 1px solid #d5e2da;
  border-radius: 10px;
  background: var(--surface);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.rev-input-box:hover {
  border-color: #9fb9aa;
}

.rev-input-box:focus-within {
  border-color: var(--brand-600);
  box-shadow: 0 0 0 3px rgb(3 178 103 / 14%);
}

.rev-input-icon {
  flex: none;
  color: #84998e;
}

.rev-input-box input {
  flex: 1 1 0;
  min-width: 0;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font-size: 13px;
  outline: none;
}

.rev-input-box input::placeholder {
  color: #8a9f93;
}

.rev-input-box input:focus-visible {
  outline: none;
}

.rev-field--date-range {
  flex: 0 1 460px;
  max-width: 100%;
}

.rev-date-range {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}

.rev-date-sep {
  color: #8a9f93;
  font-weight: 600;
}

button.rev-search-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 40px;
  padding: 0 24px;
  border: 1px solid var(--brand-700);
  border-radius: 10px;
  background: var(--brand-700);
  color: #fff;
  font-size: 13.5px;
  font-weight: 650;
  white-space: nowrap;
  box-shadow: 0 3px 10px rgb(2 128 74 / 18%);
  cursor: pointer;
  transition: background 0.16s ease, border-color 0.16s ease;
}

button.rev-search-btn:hover {
  border-color: var(--brand-800);
  background: var(--brand-800);
  color: #fff;
}

.rev-active-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 11px 22px;
  border-top: 1px solid #edf3ef;
  font-size: 12.5px;
}

.rev-active-label {
  color: #6b8075;
  font-weight: 600;
}

.rev-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border: 1px solid #dce7e1;
  border-radius: 7px;
  background: #f6f9f7;
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 600;
}

.rev-chip--extra {
  border-color: #c5e8d5;
  background: #eefbf4;
  color: var(--brand-800);
}

button.rev-chip-close {
  display: inline-grid;
  place-items: center;
  width: 18px;
  height: 18px;
  min-height: 0;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--brand-700);
  cursor: pointer;
}

button.rev-chip-close:hover {
  background: #d6f3e4;
  color: var(--brand-900);
}

.rev-active-hint {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #7c9286;
  font-size: 12px;
}

.rev-export-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 12px 22px;
  border-top: 1px solid #e8efea;
  background: #fafdfb;
}

.rev-export-copy {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: #5e7469;
  font-size: 12.5px;
  line-height: 1.5;
}

.rev-export-icon {
  flex: none;
  color: var(--brand-700);
}

button.rev-export-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 15px;
  border: 1px solid #cfe0d6;
  border-radius: 9px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

button.rev-export-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-800);
}

button.rev-export-btn:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  cursor: not-allowed;
}

.rev-export-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 11px 22px;
  border-top: 1px solid #efc9c1;
  background: var(--risk-bg);
  color: var(--risk-text);
  font-size: 13px;
}

.rev-export-error-copy {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

button.rev-retry-btn {
  min-height: 32px;
  padding: 4px 12px;
  border: 1px solid var(--risk-border);
  border-radius: 8px;
  background: var(--surface);
  color: var(--risk-text);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

button.rev-retry-btn:hover {
  background: #fff5f3;
}

@media (max-width: 900px) {
  .rev-filter-row--top {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rev-field--date-range {
    flex: 1 1 100%;
  }
}

@media (max-width: 600px) {
  .rev-filter-head {
    padding: 14px 16px 12px;
  }

  .rev-filter-form {
    padding: 0 16px 14px;
  }

  .rev-filter-row--top {
    grid-template-columns: minmax(0, 1fr);
  }

  .rev-date-range {
    grid-template-columns: minmax(0, 1fr);
  }

  .rev-date-sep {
    display: none;
  }

  button.rev-search-btn {
    width: 100%;
  }

  .rev-active-bar,
  .rev-export-bar,
  .rev-export-error {
    padding: 11px 16px;
  }

  button.rev-export-btn {
    width: 100%;
  }
}
</style>
