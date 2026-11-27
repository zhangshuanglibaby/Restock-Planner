<script setup lang="ts">
import { computed } from 'vue';
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Clock,
  FileText,
  Info,
  Layers,
  Plus,
  RefreshCw,
  Sparkles
} from '@lucide/vue';
import {
  formatClockAndDate,
  isDocumentSynced,
  type BuildTask,
  type DocumentDetail,
  type DocumentRow
} from '../../types/documents';

interface Props {
  rows: DocumentRow[];
  total: number;
  detail: DocumentDetail | null;
  dirty: boolean;
  building: boolean;
  activeBuilding: boolean;
  saving: boolean;
  creatingRequest: boolean;
  buildTask: BuildTask | null;
  buildError: string;
  listLoading: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  rows: () => [],
  total: 0,
  detail: null,
  dirty: false,
  building: false,
  activeBuilding: false,
  saving: false,
  creatingRequest: false,
  buildTask: null,
  buildError: '',
  listLoading: false
});

const emit = defineEmits<{
  (e: 'reindex'): void;
  (e: 'create'): void;
  (e: 'poll'): void;
}>();

const isAllLoaded = computed(() => props.total <= props.rows.length);

const activeCount = computed(
  () => props.rows.filter((row) => isDocumentSynced(row)).length
);

const pendingCount = computed(
  () => props.rows.filter((row) => !isDocumentSynced(row)).length
);

const failedCount = computed(
  () => props.rows.filter((row) => row.index_status === 'failed').length
);

// 统计当前已加载资料中最新的修改或构建完成时间，绝不伪造时间。
const latestActivity = computed(() => {
  const candidates: string[] = [];
  if (props.buildTask?.status === 'updated' && props.buildTask.finished_at) {
    candidates.push(props.buildTask.finished_at);
  }
  for (const row of props.rows) {
    if (row.updated_at) candidates.push(row.updated_at);
  }
  let latest: string | null = null;
  let latestTs = -Infinity;
  for (const value of candidates) {
    const ts = Date.parse(value);
    if (!Number.isNaN(ts) && ts > latestTs) {
      latestTs = ts;
      latest = value;
    }
  }
  return formatClockAndDate(latest);
});

const latestActivityLabel = computed(() => {
  if (props.buildTask?.status === 'updated' && props.buildTask.finished_at) {
    return '最近一次重建';
  }
  return '最近修改时间';
});

const indexHeadline = computed(() => {
  if (props.listLoading && props.total === 0) return '正在读取索引状态…';
  if (props.buildTask?.status === 'queued') return '资料已排队，等待建立索引';
  if (props.activeBuilding) return '正在建立索引';
  if (props.total === 0) return '尚无可检索资料';
  if (props.buildError || failedCount.value > 0) return '索引重建未完成';
  if (activeCount.value === 0) return '暂无可检索资料';
  if (pendingCount.value > 0) return '部分资料索引未就绪';
  return `已激活 ${activeCount.value} 份 · 全部同步`;
});

const indexHint = computed<{ text: string; tone: 'ok' | 'warn' | 'risk' }>(() => {
  if (props.total === 0) return { text: '上传 .md 文件后，系统会自动建立索引', tone: 'warn' };
  if (props.dirty) return { text: '当前修改尚未保存；保存后会自动排队建立索引', tone: 'warn' };
  if (props.buildTask?.status === 'queued') return { text: '已自动加入队列，无需手动操作', tone: 'warn' };
  if (props.activeBuilding) return { text: '系统正在处理，请稍候；变更中的资料暂不可检索', tone: 'warn' };
  if (props.buildError || failedCount.value > 0) return { text: '建立索引失败，可重试；未同步的资料暂不可检索', tone: 'risk' };
  if (pendingCount.value > 0) return { text: '仍有资料未建立当前版本索引，可点击重试索引', tone: 'warn' };
  return { text: '全部资料索引已与当前文本版本同步', tone: 'ok' };
});

/*
 * 三步生效流程（保存正文 -> 重建索引 -> AI 可检索）状态推导：
 * 严格根据服务端返回的文档状态与当前未保存修改呈现，不假定已生效。
 */
const stepSaveState = computed<'done' | 'current' | 'pending'>(() => {
  if (props.dirty) return 'current';
  if (props.total > 0) return 'done';
  return 'pending';
});

const stepSaveSub = computed(() => {
  if (props.dirty) return '有未保存修改';
  if (props.detail) return `文本 v${props.detail.text_version} 已落盘`;
  if (props.total > 0) return `共 ${props.total} 份已落盘`;
  return '等待上传资料';
});

const stepBuildState = computed<'done' | 'current' | 'risk' | 'pending'>(() => {
  if (props.total === 0) return 'pending';
  if (props.buildError || failedCount.value > 0) return 'risk';
  if (props.activeBuilding || props.buildTask?.status === 'queued' || props.dirty || pendingCount.value > 0) return 'current';
  return 'done';
});

const stepBuildTitle = computed(() => {
  if (props.buildTask?.status === 'queued') return '排队中';
  if (props.buildTask?.status === 'building' || props.activeBuilding) return '正在建立索引';
  if (props.buildError || failedCount.value > 0) return '建立失败';
  if (props.total > 0 && pendingCount.value === 0 && !props.dirty) return '索引已就绪';
  return '自动建立索引';
});

const stepBuildSub = computed(() => {
  if (props.total === 0) return '等待上传资料';
  if (props.buildTask?.status === 'building') return `已处理 ${props.buildTask.completed_count} / ${props.buildTask.document_count} 份`;
  if (props.buildTask?.status === 'queued') return '等待后台处理';
  if (props.activeBuilding) return '服务端处理中';
  if (props.buildError || failedCount.value > 0) return '可重试';
  if (props.dirty) return '保存后自动排队';
  if (pendingCount.value > 0) return '需检查并重试';
  return `${activeCount.value} 份已同步`;
});

const stepLiveState = computed<'done' | 'current' | 'pending'>(() => {
  if (props.total === 0 || activeCount.value === 0) return 'pending';
  if (pendingCount.value === 0 && !props.dirty && !props.activeBuilding && !props.buildError) {
    return 'done';
  }
  return 'current';
});

const stepLiveSub = computed(() => {
  if (props.total === 0 || activeCount.value === 0) return '等待首次激活';
  if (stepLiveState.value === 'done') return `${activeCount.value} 份已激活`;
  return `${activeCount.value} 份可检索，其余等待处理`;
});

const canRetryUnindexed = computed(() =>
  props.total > 0 && !props.listLoading && !props.activeBuilding && !props.buildError && pendingCount.value > 0
);

const retryDisabled = computed(
  () => props.building || props.activeBuilding || props.saving || props.creatingRequest || props.dirty
);
</script>

<template>
  <div class="doc-overview">
    <section class="doc-stats" aria-label="资料概览">
      <div class="workspace-card doc-stat-card">
        <span class="doc-stat-icon doc-stat-icon--brand" aria-hidden="true">
          <file-text :size="18" />
        </span>
        <div class="doc-stat-body">
          <span class="doc-stat-label">已登记资料</span>
          <strong class="doc-stat-value">{{ total }}<em>份</em></strong>
          <span class="doc-stat-foot">
            {{
              total === 0
                ? '先上传第一份 .md 资料'
                : isAllLoaded
                  ? '可查看和维护 Markdown 原文'
                  : `当前页展示 ${rows.length} 份`
            }}
          </span>
        </div>
      </div>

      <div class="workspace-card doc-stat-card">
        <span class="doc-stat-icon doc-stat-icon--ok" aria-hidden="true">
          <sparkles :size="18" />
        </span>
        <div class="doc-stat-body">
          <span class="doc-stat-label">{{ isAllLoaded ? 'AI 可检索' : '本页 AI 可检索' }}</span>
          <strong class="doc-stat-value">{{ activeCount }}<em>份</em></strong>
          <span class="doc-stat-foot">与当前正文版本同步</span>
        </div>
      </div>

      <div class="workspace-card doc-stat-card">
        <span
          :class="['doc-stat-icon', failedCount > 0 ? 'doc-stat-icon--risk' : 'doc-stat-icon--warn']"
          aria-hidden="true"
        >
          <refresh-cw :size="18" />
        </span>
        <div class="doc-stat-body">
          <span class="doc-stat-label">{{ isAllLoaded ? '待处理 / 失败' : '本页待处理 / 失败' }}</span>
          <strong class="doc-stat-value">{{ pendingCount }}<em>份</em></strong>
          <span class="doc-stat-foot">
            {{
              total === 0
                ? '暂无待处理资料'
                : failedCount > 0
                  ? `其中 ${failedCount} 份构建失败`
                  : pendingCount > 0
                    ? '尚有资料索引未就绪'
                    : '全部与文本同步'
            }}
          </span>
        </div>
      </div>

      <div class="workspace-card doc-stat-card">
        <span class="doc-stat-icon doc-stat-icon--info" aria-hidden="true">
          <clock :size="18" />
        </span>
        <div class="doc-stat-body">
          <span class="doc-stat-label">{{ latestActivityLabel }}</span>
          <strong class="doc-stat-value doc-stat-value--time">{{ latestActivity.clock }}</strong>
          <span class="doc-stat-foot">{{ latestActivity.dateHint }}</span>
        </div>
      </div>
    </section>

    <section class="workspace-card doc-index-bar" aria-label="索引状态与操作">
      <div class="doc-index-main">
        <div class="doc-index-head">
          <span class="doc-index-icon" aria-hidden="true">
            <layers :size="20" />
          </span>
          <div class="doc-index-copy">
            <span class="doc-index-kicker">当前 AI 可检索状态</span>
            <strong class="doc-index-title">{{ indexHeadline }}</strong>
            <small :class="['doc-index-hint', `doc-index-hint--${indexHint.tone}`]">
              {{ indexHint.text }}
            </small>
          </div>
        </div>

        <div class="doc-steps" aria-label="生效流程">
          <div :class="['doc-step', `is-${stepSaveState}`]">
            <span class="doc-step-node" aria-hidden="true">
              <check v-if="stepSaveState === 'done'" :size="13" />
              <span v-else>1</span>
            </span>
            <span class="doc-step-text">
              <b>保存资料</b>
              <span>{{ stepSaveSub }}</span>
            </span>
          </div>

          <div :class="['doc-step-line', { 'is-active': stepSaveState === 'done' }]" aria-hidden="true">
            <i></i>
          </div>

          <div :class="['doc-step', `is-${stepBuildState}`]">
            <span class="doc-step-node" aria-hidden="true">
              <check v-if="stepBuildState === 'done'" :size="13" />
              <span v-else>2</span>
            </span>
            <span class="doc-step-text">
              <b>{{ stepBuildTitle }}</b>
              <span>{{ stepBuildSub }}</span>
            </span>
          </div>

          <div :class="['doc-step-line', { 'is-active': stepBuildState === 'done' }]" aria-hidden="true">
            <i></i>
          </div>

          <div :class="['doc-step', `is-${stepLiveState}`]">
            <span class="doc-step-node" aria-hidden="true">
              <check v-if="stepLiveState === 'done'" :size="13" />
              <span v-else>3</span>
            </span>
            <span class="doc-step-text">
              <b>AI 可检索</b>
              <span>{{ stepLiveSub }}</span>
            </span>
          </div>
        </div>

        <div class="doc-index-actions">
          <button v-if="canRetryUnindexed" type="button" class="doc-btn doc-btn--primary" :disabled="retryDisabled" @click="emit('reindex')">
            <refresh-cw :size="15" aria-hidden="true" />
            <span>重试索引</span>
          </button>
          <button type="button" class="doc-btn" :disabled="creatingRequest" @click="emit('create')">
            <plus :size="15" aria-hidden="true" />
            <span>上传资料</span>
          </button>
        </div>
      </div>

      <div
        v-if="dirty || buildTask?.status === 'queued' || buildTask?.status === 'building' || buildError || (buildTask?.status === 'updated' && !buildError && !activeBuilding && pendingCount === 0)"
        class="doc-index-banners"
        aria-live="polite"
      >
        <p v-if="dirty" class="doc-banner doc-banner--warn" role="status">
          <info :size="15" aria-hidden="true" />
          <span>修改尚未保存；保存后系统会自动排队建立索引。</span>
        </p>

        <p v-if="buildTask?.status === 'queued'" class="doc-banner doc-banner--info doc-banner--moving" role="status">
          <refresh-cw :size="15" class="is-spinning" aria-hidden="true" />
          <span>资料已入队，正在等待自动建立索引，无需手动操作。</span>
        </p>

        <div v-if="buildTask?.status === 'building'" class="doc-progress-box doc-banner--moving" role="status">
          <div class="doc-progress-meta">
            <refresh-cw :size="15" class="is-spinning" aria-hidden="true" />
            <span>正在建立索引：已处理 {{ buildTask.completed_count }} / {{ buildTask.document_count }} 份资料；变更中的资料暂不可检索。</span>
          </div>
          <progress class="doc-progress-bar" :value="buildTask.completed_count" :max="Math.max(1, buildTask.document_count)"></progress>
        </div>

        <div v-if="buildError" class="doc-banner doc-banner--risk" role="alert">
          <div class="doc-banner-copy">
            <alert-circle :size="15" aria-hidden="true" />
            <span>{{ buildError }}</span>
          </div>
          <div class="doc-banner-actions">
            <button type="button" class="doc-btn doc-btn--sm" @click="emit('poll')">刷新状态</button>
            <button v-if="!activeBuilding" type="button" class="doc-btn doc-btn--sm doc-btn--primary" :disabled="retryDisabled" @click="emit('reindex')">重试索引</button>
          </div>
        </div>

        <p v-if="buildTask?.status === 'updated' && !buildError && !activeBuilding && pendingCount === 0" class="doc-banner doc-banner--ok" role="status">
          <check-circle-2 :size="15" aria-hidden="true" />
          <span>索引已自动建立并激活；可在下方验证资料检索。</span>
        </p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.doc-overview {
  display: grid;
  gap: 16px;
}

.doc-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.doc-stat-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
}

.doc-stat-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 40px;
  height: 40px;
  border-radius: 11px;
}

.doc-stat-icon--brand {
  background: #e9fbf2;
  color: var(--brand-700);
}

.doc-stat-icon--ok {
  background: var(--success-bg);
  color: var(--success-text);
}

.doc-stat-icon--warn {
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-stat-icon--risk {
  background: var(--risk-bg);
  color: var(--risk-text);
}

.doc-stat-icon--info {
  background: #e9f2fa;
  color: #2c628f;
}

.doc-stat-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.doc-stat-label {
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.doc-stat-value {
  margin-top: 2px;
  color: var(--text-primary);
  font-size: 22px;
  font-weight: 750;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.doc-stat-value em {
  margin-left: 3px;
  color: #7c9286;
  font-size: 12px;
  font-style: normal;
  font-weight: 500;
  letter-spacing: 0;
}

.doc-stat-value--time {
  font-size: 21px;
}

.doc-stat-foot {
  margin-top: 2px;
  color: #72887d;
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.doc-index-bar {
  padding: 18px 22px;
}

.doc-index-main {
  display: grid;
  grid-template-columns: minmax(240px, 1fr) minmax(300px, 1.15fr) auto;
  align-items: center;
  gap: 20px;
}

.doc-index-head {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.doc-index-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 42px;
  height: 42px;
  border: 1px solid #c9ebd9;
  border-radius: 12px;
  background: linear-gradient(140deg, #e9fbf2, #dcf7ea);
  color: var(--brand-700);
}

.doc-index-copy {
  min-width: 0;
}

.doc-index-kicker {
  display: block;
  color: #6b8075;
  font-size: 11.5px;
  font-weight: 600;
}

.doc-index-title {
  display: block;
  margin-top: 2px;
  color: var(--text-primary);
  font-size: 16px;
  font-weight: 750;
  line-height: 1.3;
}

.doc-index-hint {
  display: block;
  margin-top: 3px;
  font-size: 12px;
  line-height: 1.4;
}

.doc-index-hint--warn {
  color: var(--warning-text);
}

.doc-index-hint--ok {
  color: var(--success-text);
}

.doc-index-hint--risk {
  color: var(--risk-text);
}

.doc-steps {
  display: flex;
  align-items: center;
  min-width: 0;
}

.doc-step {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.doc-step-node {
  display: grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  border: 1.5px solid #cfdbd3;
  border-radius: 50%;
  background: var(--surface);
  color: #7c9086;
  font-size: 11px;
  font-weight: 750;
}

.doc-step.is-done .doc-step-node {
  border-color: var(--brand-600);
  background: var(--brand-600);
  color: #fff;
}

.doc-step.is-current .doc-step-node {
  border-color: #d9a23e;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-step.is-risk .doc-step-node {
  border-color: var(--risk-border);
  background: var(--risk-bg);
  color: var(--risk-text);
}

.doc-step-text {
  min-width: 0;
}

.doc-step-text b {
  display: block;
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
}

.doc-step-text span {
  display: block;
  color: #72887d;
  font-size: 11px;
  white-space: nowrap;
}

.doc-step-line {
  position: relative;
  flex: 1 1 20px;
  min-width: 14px;
  height: 2px;
  margin: 0 10px;
  border-radius: 2px;
  background: #e3ebe6;
  overflow: hidden;
}

.doc-step-line i {
  position: absolute;
  inset: 0;
  background: var(--brand-600);
  transform: scaleX(0);
  transform-origin: left;
  transition: transform 0.2s ease;
}

.doc-step-line.is-active i {
  transform: scaleX(1);
}

.doc-index-actions {
  display: flex;
  align-items: center;
  gap: 9px;
  flex: none;
}

.doc-btn {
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
  transition: background 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.doc-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-800);
}

.doc-btn.doc-btn--primary {
  border-color: var(--brand-700);
  background: var(--brand-700);
  color: #fff;
  box-shadow: 0 3px 10px rgb(2 128 74 / 18%);
}

.doc-btn.doc-btn--primary:hover:not(:disabled) {
  border-color: var(--brand-800);
  background: var(--brand-800);
  color: #fff;
}

.doc-btn.doc-btn--sm {
  min-height: 32px;
  padding: 0 12px;
  border-radius: 8px;
  font-size: 12.5px;
}

button.doc-btn:disabled,
button.doc-btn.doc-btn--primary:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  box-shadow: none;
  cursor: not-allowed;
}

.doc-index-banners {
  display: grid;
  gap: 10px;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid #e8efea;
}

.doc-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin: 0;
  padding: 10px 13px;
  border: 1px solid transparent;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.5;
}

.doc-banner-copy {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.doc-banner-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.doc-banner--warn {
  justify-content: flex-start;
  border-color: #ead6a9;
  border-left: 3px solid #c98f22;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-banner--info {
  justify-content: flex-start;
  border-color: #c6dcec;
  background: #e9f2fa;
  color: #2c628f;
}

.doc-banner--ok {
  justify-content: flex-start;
  border-color: #c6e3d5;
  background: var(--success-bg);
  color: var(--success-text);
}

.doc-banner--risk {
  border-color: #efc9c1;
  background: var(--risk-bg);
  color: var(--risk-text);
}

.doc-progress-box {
  display: grid;
  gap: 8px;
  padding: 11px 13px;
  border: 1px solid #c9ebd9;
  border-radius: 9px;
  background: #f5fbf8;
}

.doc-banner--moving {
  position: relative;
  overflow: hidden;
}

.doc-banner--moving::after {
  content: '';
  position: absolute;
  inset: 0;
  pointer-events: none;
  background: linear-gradient(100deg, transparent 20%, rgb(3 178 103 / 9%) 50%, transparent 80%);
  transform: translateX(-100%);
  animation: doc-sheen 2.5s ease-in-out infinite;
}

@keyframes doc-sheen {
  to { transform: translateX(100%); }
}

.doc-progress-meta {
  color: var(--brand-800);
  font-size: 12.5px;
  font-weight: 600;
}

.doc-progress-bar {
  width: 100%;
  height: 7px;
  border: 0;
  border-radius: 99px;
  background: #e2eee7;
  appearance: none;
  overflow: hidden;
}

.doc-progress-bar::-webkit-progress-bar {
  border-radius: 99px;
  background: #e2eee7;
}

.doc-progress-bar::-webkit-progress-value {
  border-radius: 99px;
  background: linear-gradient(90deg, var(--brand-500), var(--brand-700));
}

.doc-progress-bar::-moz-progress-bar {
  border-radius: 99px;
  background: linear-gradient(90deg, var(--brand-500), var(--brand-700));
}

.is-spinning {
  animation: doc-spin 1.1s linear infinite;
}

@keyframes doc-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1120px) {
  .doc-index-main {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }

  .doc-index-actions {
    flex-wrap: wrap;
  }
}

@media (max-width: 820px) {
  .doc-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .doc-index-bar {
    padding: 14px 16px;
  }

  .doc-steps {
    flex-wrap: wrap;
    gap: 10px 14px;
  }

  .doc-step-line {
    display: none;
  }
}

@media (max-width: 480px) {
  .doc-stats {
    grid-template-columns: minmax(0, 1fr);
  }

  .doc-index-actions {
    width: 100%;
  }

  .doc-index-actions .doc-btn {
    flex: 1 1 130px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .is-spinning, .doc-banner--moving::after {
    animation: none;
  }
}
</style>
