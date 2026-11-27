<script setup lang="ts">
import { computed } from 'vue';
import { Check, Info, Pencil } from '@lucide/vue';
import type { ReviewRow } from '../../types/reviews';

interface Props {
  rows: ReviewRow[];
  total: number;
  page: number;
  loading: boolean;
  hasError: boolean;
  scopeNote: string;
}

const props = withDefaults(defineProps<Props>(), {
  rows: () => [],
  total: 0,
  page: 1,
  loading: false,
  hasError: false,
  scopeNote: '默认当前批次'
});

const unavailable = computed(() => props.loading || props.hasError);

// 服务端当前列表接口仅返回当前页记录与总条数，多页场景明确标明“本页”口径，不捏造跨页聚合数。
const isAllLoaded = computed(() => props.total <= props.rows.length);

const confirmedCount = computed(
  () => props.rows.filter((row) => row.action === 'confirm').length
);

const adjustedCount = computed(
  () => props.rows.filter((row) => row.action === 'adjust').length
);

const needsDataCount = computed(
  () => props.rows.filter((row) => row.action === 'needs_data').length
);

const pageSuffix = computed(() => `当前第 ${props.page} 页 · 共 ${props.rows.length} 条`);
</script>

<template>
  <section class="rev-stats" aria-label="复核记录概览">
    <div class="workspace-card rev-stat-card">
      <span class="rev-stat-icon rev-stat-icon--brand" aria-hidden="true">
        <check :size="18" />
      </span>
      <div class="rev-stat-body">
        <span class="rev-stat-label">当前范围复核记录</span>
        <strong class="rev-stat-value">
          <template v-if="!unavailable">{{ total }}<em>条</em></template>
          <span v-else class="rev-stat-dash">—</span>
        </strong>
        <span class="rev-stat-foot">{{ scopeNote }}</span>
      </div>
    </div>

    <div class="workspace-card rev-stat-card">
      <span class="rev-stat-icon rev-stat-icon--confirm" aria-hidden="true">
        <check :size="18" />
      </span>
      <div class="rev-stat-body">
        <span class="rev-stat-label">{{ isAllLoaded ? '已确认' : '本页已确认' }}</span>
        <strong class="rev-stat-value">
          <template v-if="!unavailable">{{ confirmedCount }}<em>条</em></template>
          <span v-else class="rev-stat-dash">—</span>
        </strong>
        <span class="rev-stat-foot">{{ isAllLoaded ? '接受系统建议' : pageSuffix }}</span>
      </div>
    </div>

    <div class="workspace-card rev-stat-card">
      <span class="rev-stat-icon rev-stat-icon--adjust" aria-hidden="true">
        <pencil :size="17" />
      </span>
      <div class="rev-stat-body">
        <span class="rev-stat-label">{{ isAllLoaded ? '已调整' : '本页已调整' }}</span>
        <strong class="rev-stat-value">
          <template v-if="!unavailable">{{ adjustedCount }}<em>条</em></template>
          <span v-else class="rev-stat-dash">—</span>
        </strong>
        <span class="rev-stat-foot">{{ isAllLoaded ? '人工修改最终量' : pageSuffix }}</span>
      </div>
    </div>

    <div class="workspace-card rev-stat-card">
      <span class="rev-stat-icon rev-stat-icon--needs" aria-hidden="true">
        <info :size="18" />
      </span>
      <div class="rev-stat-body">
        <span class="rev-stat-label">{{ isAllLoaded ? '待补数据' : '本页待补数据' }}</span>
        <strong class="rev-stat-value">
          <template v-if="!unavailable">{{ needsDataCount }}<em>条</em></template>
          <span v-else class="rev-stat-dash">—</span>
        </strong>
        <span class="rev-stat-foot">{{ isAllLoaded ? '已记录核查事项' : pageSuffix }}</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.rev-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.rev-stat-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
}

.rev-stat-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 40px;
  height: 40px;
  border-radius: 11px;
}

.rev-stat-icon--brand {
  background: #e9fbf2;
  color: var(--brand-700);
}

.rev-stat-icon--confirm {
  background: var(--success-bg);
  color: var(--success-text);
}

.rev-stat-icon--adjust {
  background: #e9f2fb;
  color: #266094;
}

.rev-stat-icon--needs {
  background: var(--warning-bg);
  color: var(--warning-text);
}

.rev-stat-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.rev-stat-label {
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.rev-stat-value {
  margin-top: 2px;
  color: var(--text-primary);
  font-size: 22px;
  font-weight: 750;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.rev-stat-value em {
  margin-left: 4px;
  color: #7c9286;
  font-size: 12px;
  font-style: normal;
  font-weight: 500;
  letter-spacing: 0;
}

.rev-stat-dash {
  color: #8fa398;
}

.rev-stat-foot {
  margin-top: 2px;
  color: #72887d;
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 960px) {
  .rev-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 480px) {
  .rev-stats {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
