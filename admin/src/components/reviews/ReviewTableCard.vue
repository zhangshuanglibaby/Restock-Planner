<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink } from 'vue-router';
import {
  AlertCircle,
  ArrowRight,
  Check,
  FileSearch,
  Inbox,
  Info,
  Pencil,
  RefreshCw,
  RotateCcw
} from '@lucide/vue';
import type { ImportBatch } from '../../stores/batches';
import {
  formatReviewDateTime,
  getReviewActionLabel,
  getReviewUnitsDelta,
  type ReviewRow
} from '../../types/reviews';

interface Props {
  rows: ReviewRow[];
  total: number;
  page: number;
  maxPage: number;
  pageSize: number;
  loading: boolean;
  restoring: boolean;
  error: string;
  hasFilters: boolean;
  batches: ImportBatch[];
  currentBatchId: number | null;
  returnPath: string;
}

const props = withDefaults(defineProps<Props>(), {
  rows: () => [],
  total: 0,
  page: 1,
  maxPage: 1,
  pageSize: 20,
  loading: false,
  restoring: false,
  error: '',
  hasFilters: false,
  batches: () => [],
  currentBatchId: null,
  returnPath: '/reviews'
});

const emit = defineEmits<{
  (e: 'retry'): void;
  (e: 'clear-filters'): void;
  (e: 'go-page', page: number): void;
}>();

const rangeStart = computed(() =>
  props.total === 0 ? 0 : (props.page - 1) * props.pageSize + 1
);

const rangeEnd = computed(() => Math.min(props.page * props.pageSize, props.total));

function getBatchName(id: number): string {
  return props.batches.find((item) => item.id === id)?.name ?? `批次 ${id}`;
}

function isHistoricalBatch(id: number): boolean {
  return props.currentBatchId !== null && id !== props.currentBatchId;
}

// 详情路径必须绑定该条复核记录自己的归属批次，而不是当前全局批次指针。
function getDetailPath(row: ReviewRow): string {
  const encodedSku = encodeURIComponent(row.sku_code);
  const encodedReturn = encodeURIComponent(props.returnPath);
  return `/batches/${row.batch_id}/skus/${encodedSku}?return=${encodedReturn}`;
}
</script>

<template>
  <section class="workspace-card rev-table-card" aria-labelledby="reviews-list-title">
    <header class="workspace-card-head rev-table-head">
      <div>
        <p id="reviews-list-title" class="rev-table-title">复核记录明细</p>
        <p class="workspace-card-meta">
          共 {{ total }} 条结果 · 第 {{ page }} / {{ maxPage }} 页 · 详情按记录自身归属批次打开
        </p>
      </div>
      <span class="rev-sort-pill">按复核时间倒序</span>
    </header>

    <div v-if="restoring || loading" class="rev-state-box" role="status">
      <refresh-cw :size="20" class="rev-state-spin" aria-hidden="true" />
      <p>正在读取复核记录…</p>
    </div>

    <div v-else-if="error" class="rev-error-box" role="alert">
      <div class="rev-error-copy">
        <alert-circle :size="18" aria-hidden="true" />
        <span>{{ error }}</span>
      </div>
      <button type="button" class="rev-error-retry" @click="emit('retry')">重试</button>
    </div>

    <div v-else-if="!rows.length && total === 0" class="rev-empty-box">
      <span class="rev-empty-icon" aria-hidden="true">
        <file-search v-if="hasFilters" :size="24" />
        <inbox v-else :size="24" />
      </span>
      <p class="rev-empty-title">
        {{ hasFilters ? '未找到匹配结果' : '还没有已保存的决策记录' }}
      </p>
      <p class="rev-empty-desc">
        {{
          hasFilters
            ? '没有符合条件的复核记录，请调整或清除条件。'
            : '暂无复核记录，可先在 SKU 详情中保存复核。'
        }}
      </p>
      <button
        v-if="hasFilters"
        type="button"
        class="rev-empty-action"
        @click="emit('clear-filters')"
      >
        <rotate-ccw :size="14" aria-hidden="true" />
        <span>清除条件</span>
      </button>
      <router-link v-else to="/workspace" class="rev-empty-link">
        <span>前往补货工作台</span>
        <arrow-right :size="14" aria-hidden="true" />
      </router-link>
    </div>

    <div v-else-if="!rows.length" class="rev-empty-box">
      <span class="rev-empty-icon" aria-hidden="true">
        <file-search :size="24" />
      </span>
      <p class="rev-empty-title">当前页超出结果范围</p>
      <p class="rev-empty-desc">此页没有复核记录。</p>
      <button type="button" class="rev-empty-action" @click="emit('go-page', maxPage)">
        返回最后一页
      </button>
    </div>

    <template v-else>
      <div class="table-wrap rev-table-wrap">
        <table class="rev-table">
          <thead>
            <tr class="rev-group-row">
              <th scope="colgroup" colspan="2" class="rev-group-th rev-col-first">记录归属</th>
              <th scope="colgroup" colspan="4" class="rev-group-th rev-group-th--mid">复核决策</th>
              <th scope="colgroup" colspan="3" class="rev-group-th rev-group-th--end">复核信息</th>
            </tr>
            <tr class="rev-field-row">
              <th scope="col" class="rev-col-first">SKU</th>
              <th scope="col">归属批次</th>
              <th scope="col" class="rev-col-group-start">处理结果</th>
              <th scope="col" class="rev-col-num">系统原建议量</th>
              <th scope="col" class="rev-col-num">最终量</th>
              <th scope="col">原因 / 核查备注</th>
              <th scope="col" class="rev-col-group-start">复核人</th>
              <th scope="col">复核时间</th>
              <th scope="col" class="rev-col-action">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-for="row in rows" :key="row.id">
              <th scope="row" class="rev-col-first rev-col-sku">
                <span class="rev-sku-code">{{ row.sku_code }}</span>
              </th>

              <td class="rev-col-batch">
                <div class="rev-batch-name">{{ getBatchName(row.batch_id) }}</div>
                <div class="rev-batch-sub">
                  批次 #{{ row.batch_id }}{{ isHistoricalBatch(row.batch_id) ? ' · 历史批次' : '' }} · 规则 {{ row.rule_snapshot?.rule_version ?? '—' }} · {{ row.rule_snapshot?.stock_days == null ? '备货天数未记录' : `备货 ${row.rule_snapshot.stock_days} 天` }}
                </div>
              </td>

              <td>
                <span :class="['rev-action-badge', `rev-action-badge--${row.action}`]">
                  <check v-if="row.action === 'confirm'" :size="13" aria-hidden="true" />
                  <pencil v-else-if="row.action === 'adjust'" :size="12" aria-hidden="true" />
                  <info v-else :size="13" aria-hidden="true" />
                  <span>{{ getReviewActionLabel(row.action) }}</span>
                </span>
              </td>

              <td class="rev-col-num">
                <span v-if="row.original_units !== null" class="rev-num">
                  {{ row.original_units }}
                </span>
                <span v-else class="rev-empty">—</span>
              </td>

              <td class="rev-col-num">
                <span v-if="row.final_units !== null" class="rev-final-wrap">
                  <span class="rev-arrow" aria-hidden="true">→</span>
                  <span
                    :class="[
                      'rev-num',
                      row.action === 'adjust' ? 'rev-num--adjusted' : ''
                    ]"
                  >{{ row.final_units }}</span>
                  <span
                    v-if="getReviewUnitsDelta(row)"
                    :class="[
                      'rev-delta',
                      `rev-delta--${getReviewUnitsDelta(row)?.tone}`
                    ]"
                  >
                    {{ getReviewUnitsDelta(row)?.text }}
                  </span>
                </span>
                <span v-else class="rev-empty">—</span>
              </td>

              <td class="reviews-reason rev-col-reason">
                <span v-if="row.reason" class="rev-reason-text">{{ row.reason }}</span>
                <span v-else class="rev-empty">—</span>
              </td>

              <td class="rev-col-operator">账号 #{{ row.operator_id }}</td>

              <td class="rev-col-time">
                <div class="rev-time-clock">{{ formatReviewDateTime(row.created_at).clock }}</div>
                <div v-if="formatReviewDateTime(row.created_at).zone" class="rev-time-zone">
                  {{ formatReviewDateTime(row.created_at).zone }}
                </div>
              </td>

              <td class="rev-col-action">
                <router-link :to="getDetailPath(row)" class="rev-detail-link">
                  <span>查看详情</span>
                  <arrow-right :size="14" aria-hidden="true" />
                </router-link>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <nav class="workspace-pager workspace-card-pager rev-pager" aria-label="复核记录分页">
        <span>
          显示 {{ rangeStart }}–{{ rangeEnd }} 条，共 {{ total }} 条 · 第 {{ page }} /
          {{ maxPage }} 页
        </span>
        <div class="workspace-pager-nav">
          <button
            type="button"
            class="rev-pager-btn"
            :disabled="page <= 1"
            @click="emit('go-page', page - 1)"
          >
            上一页
          </button>
          <span class="workspace-pager-current">{{ page }}</span>
          <button
            type="button"
            class="rev-pager-btn"
            :disabled="page >= maxPage"
            @click="emit('go-page', page + 1)"
          >
            下一页
          </button>
        </div>
        <span class="workspace-pager-size">每页 {{ pageSize }} 条</span>
      </nav>
    </template>
  </section>
</template>

<style scoped>
.rev-table-card {
  min-width: 0;
}

.rev-table-head {
  padding: 18px 22px 14px;
}

.rev-table-title {
  margin: 0;
  color: var(--text-primary);
  font-size: 16px;
  font-weight: 700;
  line-height: 1.35;
}

.rev-sort-pill {
  display: inline-flex;
  align-items: center;
  padding: 5px 11px;
  border: 1px solid #dce7e1;
  border-radius: 8px;
  background: #f7faf8;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.rev-state-box {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 48px 22px;
  border-top: 1px solid #e8efea;
  color: var(--text-secondary);
  font-size: 14px;
}

.rev-state-box p {
  margin: 0;
}

.rev-state-spin {
  color: var(--brand-700);
  animation: rev-spin 1.1s linear infinite;
}

.rev-error-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin: 0 22px 22px;
  padding: 14px 16px;
  border: 1px solid #efc9c1;
  border-radius: 10px;
  background: var(--risk-bg);
  color: var(--risk-text);
  font-size: 13.5px;
}

.rev-error-copy {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

button.rev-error-retry {
  min-height: 34px;
  padding: 5px 14px;
  border: 1px solid var(--risk-border);
  border-radius: 8px;
  background: var(--surface);
  color: var(--risk-text);
  font-size: 13px;
  font-weight: 650;
  cursor: pointer;
}

button.rev-error-retry:hover {
  background: #fff5f3;
}

.rev-empty-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 48px 22px;
  border-top: 1px solid #e8efea;
  text-align: center;
}

.rev-empty-icon {
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  margin-bottom: 4px;
  border: 1px solid #dce7e1;
  border-radius: 14px;
  background: #f5f9f7;
  color: var(--brand-700);
}

.rev-empty-title {
  margin: 0;
  color: var(--text-primary);
  font-size: 15px;
  font-weight: 700;
}

.rev-empty-desc {
  margin: 0;
  max-width: 460px;
  color: var(--text-secondary);
  font-size: 13px;
}

button.rev-empty-action,
a.rev-empty-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 36px;
  margin-top: 8px;
  padding: 6px 16px;
  border: 1px solid #d5e2da;
  border-radius: 9px;
  background: #f7faf8;
  color: var(--brand-700);
  font-size: 13px;
  font-weight: 650;
  text-decoration: none;
  cursor: pointer;
}

button.rev-empty-action:hover,
a.rev-empty-link:hover {
  border-color: var(--brand-600);
  background: #edf8f2;
  color: var(--brand-800);
}

.rev-table-wrap {
  margin-top: 0;
  border: 0;
  border-top: 1px solid #e8efea;
  border-radius: 0;
  overflow-x: auto;
}

.rev-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.rev-table thead .rev-group-row th {
  padding: 8px 14px;
  border-bottom: 1px solid #e6eee9;
  background: #f4f8f6;
  color: #6b8075;
  font-size: 11.5px;
  font-weight: 650;
  text-align: center;
  letter-spacing: 0.02em;
}

.rev-table thead .rev-group-th--mid,
.rev-table thead .rev-group-th--end {
  border-left: 1px solid #e4ece7;
}

.rev-table thead .rev-field-row th {
  padding: 11px 14px;
  border-bottom: 1px solid #e4ece7;
  border-left: 0;
  background: #fafcfb;
  color: var(--text-secondary);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
}

.rev-table thead .rev-field-row th.rev-col-group-start {
  border-left: 1px solid #ebf1ed;
}

.rev-table tbody th,
.rev-table tbody td {
  padding: 15px 14px;
  border-bottom: 1px solid #edf3ef;
  vertical-align: middle;
  line-height: 1.4;
}

.rev-table tbody tr:last-child th,
.rev-table tbody tr:last-child td {
  border-bottom: 0;
}

.rev-table tbody tr:hover {
  background: #f7fbf9;
}

.rev-table .rev-col-first {
  padding-left: 22px;
}

.rev-table .rev-col-action {
  padding-right: 22px;
  text-align: right;
}

.rev-table .rev-col-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.rev-sku-code {
  color: var(--text-primary);
  font-size: 13.5px;
  font-weight: 750;
  letter-spacing: 0.01em;
}

.rev-batch-name {
  color: var(--text-primary);
  font-size: 13px;
  font-weight: 550;
}

.rev-batch-sub {
  margin-top: 2px;
  color: #7c9286;
  font-size: 11.5px;
}

.rev-action-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 650;
  line-height: 1.25;
  white-space: nowrap;
}

.rev-action-badge--confirm {
  border-color: #bee6d1;
  background: #e9f8f0;
  color: #166b47;
}

.rev-action-badge--adjust {
  border-color: #c2daf2;
  background: #ecf4fc;
  color: #215b91;
}

.rev-action-badge--needs_data {
  border-color: #f2d8a0;
  background: #fff5df;
  color: #8a5a10;
}

.rev-num {
  color: var(--text-primary);
  font-size: 14px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.rev-num--adjusted {
  color: #9e5a10;
}

.rev-final-wrap {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
}

.rev-arrow {
  color: #8ea397;
  font-size: 12.5px;
}

.rev-delta {
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 700;
  line-height: 1.35;
}

.rev-delta--up {
  background: #fff1d6;
  color: #94580c;
}

.rev-delta--down {
  background: #e9f2fb;
  color: #215b91;
}

.rev-empty {
  color: #96aaa0;
}

.rev-col-reason {
  min-width: 180px;
}

.rev-reason-text {
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.5;
}

.rev-col-operator {
  color: var(--text-secondary);
  font-size: 13px;
}

.rev-time-clock {
  color: var(--text-primary);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.rev-time-zone {
  margin-top: 2px;
  color: #7c9286;
  font-size: 11.5px;
}

td a.rev-detail-link {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  margin: 0;
  color: var(--brand-700);
  font-size: 13px;
  font-weight: 650;
  text-decoration: none;
  white-space: nowrap;
}

td a.rev-detail-link:hover {
  color: var(--brand-800);
  text-decoration: underline;
}

button.rev-pager-btn {
  min-height: 32px;
  padding: 4px 12px;
  border: 1px solid #dce7e1;
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}

button.rev-pager-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-700);
}

button.rev-pager-btn:disabled {
  border-color: #e6eee9;
  background: #f5f8f6;
  color: #9bb0a5;
  cursor: not-allowed;
}

@keyframes rev-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 600px) {
  .rev-table-head {
    padding: 14px 16px 12px;
  }

  .rev-error-box {
    margin: 0 16px 16px;
  }

  .rev-table .rev-col-first {
    padding-left: 16px;
  }

  .rev-table .rev-col-action {
    padding-right: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .rev-state-spin {
    animation: none;
  }
}
</style>
