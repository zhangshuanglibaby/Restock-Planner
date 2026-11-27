<script setup lang="ts">
import { RouterLink } from 'vue-router';
import { ArrowRight, CheckCircle2, FileText, Info, Plus, RefreshCw } from '@lucide/vue';
import {
  formatShortTime,
  isDocumentSynced,
  statusName,
  statusTone,
  type DocumentRow
} from '../../types/documents';

interface Props {
  rows: DocumentRow[];
  total: number;
  page: number;
  maxPage: number;
  selectedId: number | null;
  loading: boolean;
  error: string;
}

const props = withDefaults(defineProps<Props>(), {
  rows: () => [],
  total: 0,
  page: 1,
  maxPage: 1,
  selectedId: null,
  loading: false,
  error: ''
});

const emit = defineEmits<{
  (e: 'create'): void;
  (e: 'retry'): void;
  (e: 'go-page', page: number): void;
}>();
</script>

<template>
  <section class="workspace-card doc-dir-card" aria-label="资料列表">
    <header class="doc-card-head">
      <div>
        <h2>资料目录</h2>
        <p class="doc-card-sub">共 {{ total }} 份 · 第 {{ page }} / {{ maxPage }} 页</p>
      </div>
      <button type="button" class="doc-link-btn" @click="emit('create')">
        <plus :size="14" aria-hidden="true" />
        <span>上传</span>
      </button>
    </header>

    <div class="doc-dir-body">
      <p v-if="loading" class="doc-state-note" role="status">正在读取资料列表…</p>

      <div v-else-if="error" class="doc-state-error" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="doc-retry-btn" @click="emit('retry')">重试</button>
      </div>

      <div v-else-if="!rows.length && total === 0" class="doc-state-note">
        <p class="muted">暂无资料，请登记一份 Markdown 文档。</p>
      </div>

      <div v-else-if="!rows.length" class="doc-state-note">
        <p class="muted">此页没有资料。</p>
        <button type="button" class="doc-retry-btn" @click="emit('go-page', maxPage)">
          返回最后一页
        </button>
      </div>

      <ul v-else class="documents-items">
        <li
          v-for="row in rows"
          :key="row.id"
          :class="['doc-item', { 'is-selected': selectedId === row.id }]"
        >
          <span class="doc-item-icon" aria-hidden="true">
            <file-text :size="15" />
          </span>
          <div class="doc-item-main">
            <div class="doc-item-title-row">
              <router-link
                class="doc-item-link"
                :to="{ name: 'document-detail', params: { documentId: row.id }, query: { page } }"
                :aria-current="selectedId === row.id ? 'page' : undefined"
              >
                {{ row.title }}
              </router-link>
              <span :class="['doc-status', `doc-status--${statusTone(row.index_status)}`]">
                {{ statusName(row.index_status) }}
              </span>
            </div>
            <div class="doc-item-meta">
              <span v-if="row.index_status === 'queued' || row.index_status === 'building' || isDocumentSynced(row)" :class="['doc-item-progress', { 'is-complete': isDocumentSynced(row) }]" :role="row.index_status === 'queued' || row.index_status === 'building' ? 'status' : undefined">
                <refresh-cw v-if="row.index_status === 'queued' || row.index_status === 'building'" class="is-spinning" :size="13" aria-hidden="true" />
                <check-circle-2 v-else :size="13" aria-hidden="true" />
                <span v-if="row.index_status === 'queued'">排队中 · 等待自动处理</span>
                <span v-else-if="row.index_status === 'building'">正在构建索引 · 更新中</span>
                <span v-else>索引已更新 · AI 可检索</span>
              </span>
              <span>更新于 {{ formatShortTime(row.updated_at) }}</span>
            </div>
            <div v-if="selectedId === row.id || !isDocumentSynced(row)" class="doc-item-versions">
              <span
                :class="[
                  'doc-ver',
                  { 'doc-ver--stale': row.active_index_version !== row.text_version }
                ]"
              >
                文本 v{{ row.text_version }}
              </span>
              <arrow-right :size="12" class="doc-ver-arrow" aria-hidden="true" />
              <span
                :class="[
                  'doc-ver',
                  row.active_index_version === null ? 'doc-ver--stale' : 'doc-ver--index'
                ]"
              >
                {{ row.active_index_version === null ? '未激活' : `索引 v${row.active_index_version}` }}
              </span>
            </div>
          </div>
        </li>
      </ul>
    </div>

    <nav v-if="total > 0 && (maxPage > 1 || page > 1)" class="doc-pager" aria-label="资料分页">
      <span>共 {{ total }} 份 · 第 {{ page }} / {{ maxPage }} 页</span>
      <div class="doc-pager-nav">
        <button
          type="button"
          class="doc-pager-btn"
          :disabled="page <= 1"
          @click="emit('go-page', page - 1)"
        >
          上一页
        </button>
        <button
          type="button"
          class="doc-pager-btn"
          :disabled="page >= maxPage"
          @click="emit('go-page', page + 1)"
        >
          下一页
        </button>
      </div>
    </nav>

    <div class="doc-dir-foot">
      <info :size="14" aria-hidden="true" />
      <span>资料保存后会自动建立索引；构建期间及失败时，变更中的资料暂不可供 AI 引用。</span>
    </div>
  </section>
</template>

<style scoped>
.doc-dir-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  max-height: clamp(400px, 72vh, 720px);
  overflow: hidden;
}

.doc-card-head, .doc-pager, .doc-dir-foot {
  flex: none;
}

.doc-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid #e8efea;
}

.doc-card-head h2 {
  margin: 0;
  color: var(--text-primary);
  font-size: 15.5px;
  font-weight: 700;
}

.doc-card-sub {
  margin: 3px 0 0;
  color: #6b8075;
  font-size: 12px;
}

button.doc-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 28px;
  padding: 2px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--brand-700);
  font-size: 12.5px;
  font-weight: 650;
  cursor: pointer;
}

button.doc-link-btn:hover {
  background: #edf8f2;
  color: var(--brand-800);
}

.doc-dir-body {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.doc-state-note {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 32px 20px;
  margin: 0;
  color: var(--text-secondary);
  font-size: 13px;
  text-align: center;
}

.doc-state-note p {
  margin: 0;
}

.doc-state-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin: 14px;
  padding: 12px 14px;
  border: 1px solid #efc9c1;
  border-radius: 9px;
  background: var(--risk-bg);
  color: var(--risk-text);
  font-size: 13px;
}

button.doc-retry-btn {
  min-height: 30px;
  padding: 0 12px;
  border: 1px solid #d5e2da;
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 600;
}

button.doc-retry-btn:hover {
  border-color: var(--brand-600);
  color: var(--brand-800);
}

.documents-items {
  list-style: none;
  margin: 0;
  padding: 8px;
}

.doc-item {
  position: relative;
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr);
  gap: 11px;
  padding: 13px 14px;
  border: 1px solid transparent;
  border-radius: 10px;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.doc-item + .doc-item {
  margin-top: 4px;
}

.doc-item:hover {
  background: #f5faf7;
}

.doc-item.is-selected {
  border-color: #c7ecd9;
  background: #e9fbf2;
}

.doc-item.is-selected::before {
  content: '';
  position: absolute;
  left: -1px;
  top: 12px;
  bottom: 12px;
  width: 3px;
  border-radius: 3px;
  background: var(--brand-600);
}

.doc-item-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: #e9fbf2;
  color: var(--brand-700);
}

.doc-item-main {
  min-width: 0;
}

.doc-item-title-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

/* 使用伪元素将标题链接的点击热区扩展至整张条目卡片，同时保持链接的无障碍名称纯净。 */
.doc-item-link {
  color: var(--text-primary);
  font-size: 13.5px;
  font-weight: 650;
  line-height: 1.35;
  text-decoration: none;
  overflow-wrap: anywhere;
}

.doc-item-link::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: 10px;
}

.doc-item.is-selected .doc-item-link {
  color: var(--brand-900);
  font-weight: 700;
}

.doc-status {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 21px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.doc-status::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.doc-status--ok {
  border-color: #c6e3d5;
  background: var(--success-bg);
  color: var(--success-text);
}

.doc-status--warn {
  border-color: #ead6a9;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-status--risk {
  border-color: #efc9c1;
  background: var(--risk-bg);
  color: var(--risk-text);
}

.doc-status--building {
  border-color: #c6dcec;
  background: #e9f2fa;
  color: #2c628f;
}

.doc-status--muted {
  border-color: #dce6e0;
  background: #f2f6f4;
  color: #5e7368;
}

.doc-item-progress {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  color: #6b8075;
  font-size: 11.5px;
  line-height: 1.5;
}

.doc-item-progress svg { flex: none; }

.doc-item-progress.is-complete { color: var(--success-text); }

.doc-item-progress + span::before {
  content: '·';
  margin-right: 6px;
  color: #b9cac0;
}

.is-spinning { animation: doc-index-spin 1.1s linear infinite; }

@keyframes doc-index-spin { to { transform: rotate(360deg); } }

@media (prefers-reduced-motion: reduce) {
  .is-spinning { animation: none; }
}

.doc-item-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 5px;
  color: #6b8075;
  font-size: 11.5px;
}

.doc-item-versions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 7px;
  font-size: 11.5px;
}

.doc-ver {
  padding: 2px 7px;
  border: 1px solid #dce6e0;
  border-radius: 5px;
  background: var(--surface);
  color: var(--text-secondary);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.doc-ver--index {
  border-color: #c7ecd9;
  background: #e9fbf2;
  color: var(--brand-800);
}

.doc-ver--stale {
  border-color: #ead6a9;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-ver-arrow {
  color: #899f93;
}

.doc-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid #e8efea;
  background: #fafdfb;
  color: #6b8075;
  font-size: 12px;
}

.doc-pager-nav {
  display: flex;
  gap: 6px;
}

button.doc-pager-btn {
  min-height: 29px;
  padding: 0 11px;
  border: 1px solid #dce7e1;
  border-radius: 7px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
}

button.doc-pager-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-700);
}

button.doc-pager-btn:disabled {
  border-color: #e6eee9;
  background: #f5f8f6;
  color: #9bb0a5;
  cursor: not-allowed;
}

.doc-dir-foot {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 11px 18px;
  border-top: 1px solid #e8efea;
  color: #6b8075;
  font-size: 11.5px;
  line-height: 1.5;
}

@media (max-width: 1024px) {
  .doc-dir-card { max-height: min(55vh, 440px); }
}

@media (max-width: 600px) {
  .doc-dir-card { max-height: none; }
  .doc-dir-body { overflow-y: visible; }
  .doc-item-meta { align-items: flex-start; }
  .doc-item-progress + span::before { content: none; }
}

.doc-dir-foot svg {
  flex: none;
  margin-top: 2px;
}
</style>
