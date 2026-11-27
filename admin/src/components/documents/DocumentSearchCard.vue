<script setup lang="ts">
import { computed } from 'vue';
import { AlertCircle, Info, Search, Sparkles } from '@lucide/vue';
import type { SearchResult } from '../../types/documents';

interface Props {
  query: string;
  lastSearchedQuery: string;
  result: SearchResult | null;
  error: string;
  searching: boolean;
  activeDocsCount: number;
}

const props = withDefaults(defineProps<Props>(), {
  query: '',
  lastSearchedQuery: '',
  result: null,
  error: '',
  searching: false,
  activeDocsCount: 0
});

const emit = defineEmits<{
  (e: 'update:query', value: string): void;
  (e: 'search'): void;
}>();

interface TextSegment {
  text: string;
  highlight: boolean;
}

const stateBadgeText = computed(() =>
  props.activeDocsCount > 0 ? `已激活 · ${props.activeDocsCount} 份可检索` : '暂无可检索资料'
);

// 将命中片段安全拆分为高亮/普通文本，完全不依赖 v-html。
function highlightSegments(content: string): TextSegment[] {
  const term = props.lastSearchedQuery.trim();
  if (!term || term.length < 2) {
    return [{ text: content, highlight: false }];
  }
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const matcher = new RegExp(`(${escaped})`, 'gi');
  const parts = content.split(matcher);
  return parts
    .filter((part) => part.length > 0)
    .map((part) => ({
      text: part,
      highlight: part.toLowerCase() === term.toLowerCase()
    }));
}

function onInput(event: Event): void {
  emit('update:query', (event.target as HTMLInputElement).value);
}
</script>

<template>
  <section class="workspace-card doc-search-card" aria-labelledby="documents-search-title">
    <header class="doc-search-head">
      <div>
        <h2 id="documents-search-title">验证已激活资料</h2>
        <p class="doc-search-sub">仅返回已与当前正文同步的真实索引片段，不用编辑框内容伪装命中</p>
      </div>
      <span :class="['doc-live-pill', { 'is-active': activeDocsCount > 0 }]">
        {{ stateBadgeText }}
      </span>
    </header>

    <div class="doc-search-body">
      <form class="doc-search-form" @submit.prevent="emit('search')">
        <div class="workspace-search-box doc-search-box">
          <search class="workspace-search-icon" :size="17" aria-hidden="true" />
          <input
            :value="query"
            aria-label="检索词"
            minlength="2"
            maxlength="200"
            placeholder="输入政策关键词，例如「补货周期」"
            @input="onInput"
          />
        </div>
        <button
          type="submit"
          class="doc-search-submit"
          :disabled="searching"
        >
          <search :size="15" aria-hidden="true" />
          <span>{{ searching ? '正在检索…' : '检索已激活索引' }}</span>
        </button>
      </form>

      <div v-if="error" class="doc-search-alert doc-search-alert--risk" role="alert">
        <div class="doc-search-alert-copy">
          <alert-circle :size="15" aria-hidden="true" />
          <span>{{ error }}</span>
        </div>
        <button type="button" class="doc-retry-btn" @click="emit('search')">重试检索</button>
      </div>

      <p
        v-if="result?.status === 'unbuilt'"
        class="doc-search-alert doc-search-alert--muted"
        role="status"
      >
        <info :size="15" aria-hidden="true" />
        <span>尚无可检索索引；上传资料后会自动建立，请等待状态变为可检索。</span>
      </p>

      <p
        v-else-if="result?.status === 'embedding_unavailable'"
        class="doc-search-alert doc-search-alert--risk"
        role="alert"
      >
        <alert-circle :size="15" aria-hidden="true" />
        <span>向量模型不可用，无法确认新资料的检索效果；请恢复后重试。</span>
      </p>

      <p
        v-else-if="result?.status === 'no_evidence'"
        class="doc-search-alert doc-search-alert--muted"
        role="status"
      >
        <info :size="15" aria-hidden="true" />
        <span>当前已激活索引没有可靠命中；请修改检索词或核对版本。</span>
      </p>

      <p
        v-else-if="!result && !error && activeDocsCount === 0"
        class="doc-search-alert doc-search-alert--muted"
      >
        <info :size="15" aria-hidden="true" />
        <span>暂无可检索索引；新资料上传后自动建立，已有未建索引的资料可点击“重试索引”。</span>
      </p>

      <div v-else-if="result?.status === 'ok' && result.items.length" class="doc-hits-wrap">
        <div class="doc-hits-head">
          <sparkles :size="15" aria-hidden="true" />
          <span>命中 <b>{{ result.items.length }}</b> 条来自已激活索引的片段</span>
        </div>

        <ul class="documents-hits">
          <li
            v-for="hit in result.items"
            :key="`${hit.document_id}-${hit.position}-${hit.index_version}`"
            class="doc-hit-card"
          >
            <div class="doc-hit-title-row">
              <strong>{{ hit.title }}</strong>
              <span class="doc-hit-badge">
                文本第 {{ hit.text_version }} 版 · 索引第 {{ hit.index_version }} 版
              </span>
            </div>
            <div class="doc-hit-meta">
              资料 #{{ hit.document_id }} · 章节「{{ hit.heading || '正文' }}」 · 位置 {{ hit.position }}
            </div>
            <p class="doc-hit-snippet">
              <template
                v-for="(seg, index) in highlightSegments(hit.content)"
                :key="`${hit.document_id}-${hit.position}-${index}`"
              >
                <mark v-if="seg.highlight">{{ seg.text }}</mark>
                <template v-else>{{ seg.text }}</template>
              </template>
            </p>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.doc-search-card {
  margin-top: 16px;
}

.doc-search-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 16px 22px;
  border-bottom: 1px solid #e8efea;
}

.doc-search-head h2 {
  margin: 0;
  color: var(--text-primary);
  font-size: 15.5px;
  font-weight: 700;
}

.doc-search-sub {
  margin: 3px 0 0;
  color: #6b8075;
  font-size: 12px;
}

.doc-live-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #6b8075;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.doc-live-pill::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #9bb0a5;
}

.doc-live-pill.is-active {
  color: var(--success-text);
}

.doc-live-pill.is-active::before {
  background: var(--brand-600);
}

.doc-search-body {
  padding: 18px 22px 22px;
}

.doc-search-form {
  display: flex;
  align-items: stretch;
  gap: 10px;
}

.doc-search-box {
  background: #f7faf8;
}

.doc-search-box:focus-within {
  background: var(--surface);
}

button.doc-search-submit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  flex: none;
  min-height: 44px;
  padding: 0 20px;
  border: 1px solid var(--brand-700);
  border-radius: 10px;
  background: var(--brand-700);
  color: #fff;
  font-size: 13.5px;
  font-weight: 650;
  white-space: nowrap;
  box-shadow: 0 3px 10px rgb(2 128 74 / 18%);
  cursor: pointer;
}

button.doc-search-submit:hover:not(:disabled) {
  border-color: var(--brand-800);
  background: var(--brand-800);
  color: #fff;
}

button.doc-search-submit:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  box-shadow: none;
  cursor: not-allowed;
}

.doc-search-alert {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin: 14px 0 0;
  padding: 12px 14px;
  border: 1px solid transparent;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.5;
}

.doc-search-alert-copy {
  display: flex;
  align-items: center;
  gap: 8px;
}

.doc-search-alert--muted {
  justify-content: flex-start;
  border: 1px dashed #cfdbd3;
  background: #f7faf8;
  color: var(--text-secondary);
}

.doc-search-alert--risk {
  border-color: #efc9c1;
  background: var(--risk-bg);
  color: var(--risk-text);
}

button.doc-retry-btn {
  min-height: 30px;
  padding: 0 12px;
  border: 1px solid #d5e2da;
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 600;
}

.doc-hits-wrap {
  margin-top: 16px;
}

.doc-hits-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 10px;
  color: var(--text-secondary);
  font-size: 12.5px;
}

.doc-hits-head svg {
  color: var(--brand-700);
}

.doc-hits-head b {
  color: var(--brand-800);
}

.documents-hits {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
  overflow-wrap: anywhere;
}

.doc-hit-card {
  padding: 14px 16px;
  border: 1px solid #e2ece6;
  border-radius: 10px;
  background: var(--surface);
}

.doc-hit-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.doc-hit-title-row strong {
  color: var(--text-primary);
  font-size: 13.5px;
  font-weight: 700;
}

.doc-hit-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid #c6e3d5;
  border-radius: 6px;
  background: var(--success-bg);
  color: var(--success-text);
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.doc-hit-badge::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.doc-hit-meta {
  margin: 5px 0 8px;
  color: #6b8075;
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.doc-hit-snippet {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f7faf8;
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.doc-hit-snippet mark {
  padding: 0 2px;
  border-radius: 3px;
  background: #fff0b8;
  color: #6b4a00;
  font-weight: 650;
}

@media (max-width: 640px) {
  .doc-search-head,
  .doc-search-body {
    padding-inline: 16px;
  }

  .doc-search-form {
    flex-direction: column;
  }

  button.doc-search-submit {
    width: 100%;
  }
}
</style>
