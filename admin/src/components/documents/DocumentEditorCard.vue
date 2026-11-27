<script setup lang="ts">
import { computed, ref } from 'vue';
import {
  AlertCircle,
  Bold,
  Check,
  CheckCircle2,
  Code as CodeIcon,
  FileText,
  Heading,
  Info,
  Italic,
  List,
  RotateCcw,
  Save
} from '@lucide/vue';
import {
  formatTime,
  isDocumentSynced,
  statusName,
  statusTone,
  versionWarning,
  type DocumentDetail
} from '../../types/documents';

interface Props {
  detail: DocumentDetail | null;
  draft: string;
  selectedId: number | null;
  loading: boolean;
  error: string;
  dirty: boolean;
  saving: boolean;
  activeBuilding: boolean;
  saveError: string;
  saveNotice: string;
}

const props = withDefaults(defineProps<Props>(), {
  detail: null,
  draft: '',
  selectedId: null,
  loading: false,
  error: '',
  dirty: false,
  saving: false,
  activeBuilding: false,
  saveError: '',
  saveNotice: ''
});

const emit = defineEmits<{
  (e: 'update:draft', value: string): void;
  (e: 'save'): void;
  (e: 'discard'): void;
  (e: 'retry-load'): void;
}>();

const textareaRef = ref<HTMLTextAreaElement | null>(null);

const synced = computed(() => (props.detail ? isDocumentSynced(props.detail) : false));

const saveDisabled = computed(() => !props.dirty || props.saving);

const footerHint = computed(() => {
  if (props.dirty) return '修改尚未保存；保存后系统会自动建立索引。';
  if (props.detail && synced.value) return '正文与已激活索引已同步';
  if (props.detail?.index_status === 'failed') return '索引建立失败 · 本资料暂不可检索';
  if (props.detail?.index_status === 'unbuilt' || props.detail?.index_status === 'pending_rebuild') return '正文已保存 · 可点击重试索引';
  return '正文已保存 · 正在自动建立索引';
});

function onInput(event: Event): void {
  emit('update:draft', (event.target as HTMLTextAreaElement).value);
}

// 为维护者提供轻量 Markdown 语法插入，直接基于当前编辑选中区间更新正文。
function applyMarkdown(kind: 'heading' | 'bold' | 'italic' | 'list'): void {
  if (props.saving) return;
  const el = textareaRef.value;
  if (!el) return;
  const start = el.selectionStart ?? props.draft.length;
  const end = el.selectionEnd ?? props.draft.length;
  const selected = props.draft.slice(start, end);
  let inserted = '';
  let cursorOffset = 0;

  if (kind === 'heading') {
    const prefix = start > 0 && props.draft[start - 1] !== '\n' ? '\n## ' : '## ';
    inserted = `${prefix}${selected || '标题'}`;
    cursorOffset = inserted.length;
  } else if (kind === 'bold') {
    inserted = `**${selected || '重点内容'}**`;
    cursorOffset = selected ? inserted.length : inserted.length - 2;
  } else if (kind === 'italic') {
    inserted = `*${selected || '说明文字'}*`;
    cursorOffset = selected ? inserted.length : inserted.length - 1;
  } else {
    const prefix = start > 0 && props.draft[start - 1] !== '\n' ? '\n- ' : '- ';
    inserted = `${prefix}${selected || '列表项'}`;
    cursorOffset = inserted.length;
  }

  const nextValue = `${props.draft.slice(0, start)}${inserted}${props.draft.slice(end)}`;
  emit('update:draft', nextValue);
  requestAnimationFrame(() => {
    el.focus();
    const pos = start + cursorOffset;
    el.setSelectionRange(pos, pos);
  });
}
</script>

<template>
  <section class="workspace-card doc-editor-card" aria-label="资料正文">
    <div v-if="loading" class="doc-editor-empty" role="status">
      <p>正在读取 Markdown 正文…</p>
    </div>

    <div v-else-if="error" class="doc-editor-empty">
      <div class="doc-alert doc-alert--risk" role="alert">
        <span>{{ error }}</span>
        <button
          v-if="selectedId"
          type="button"
          class="doc-btn doc-btn--sm"
          @click="emit('retry-load')"
        >
          重试读取
        </button>
      </div>
    </div>

    <div v-else-if="!detail" class="doc-editor-empty">
      <span class="doc-empty-icon" aria-hidden="true">
        <file-text :size="24" />
      </span>
      <p class="doc-empty-title">从目录选择文档，查看和编辑正文。</p>
      <p class="doc-empty-sub">支持直接编辑 Markdown 原文；保存后会自动建立索引。</p>
    </div>

    <template v-else>
      <header class="doc-editor-head">
        <div class="doc-editor-head-copy">
          <h2>{{ detail.title }}</h2>
          <div class="doc-editor-meta">
            <span>修改于 {{ formatTime(detail.updated_at) }}</span>
            <span class="doc-sep" aria-hidden="true">·</span>
            <span
              :class="[
                'doc-ver',
                { 'doc-ver--stale': detail.active_index_version !== detail.text_version }
              ]"
            >
              文本 v{{ detail.text_version }}
            </span>
            <span
              :class="[
                'doc-ver',
                detail.active_index_version === null ? 'doc-ver--stale' : 'doc-ver--index'
              ]"
            >
              {{
                detail.active_index_version === null
                  ? '索引未建'
                  : `索引 v${detail.active_index_version}`
              }}
            </span>
            <span :class="['doc-status', `doc-status--${statusTone(detail.index_status)}`]">
              {{ statusName(detail.index_status) }}
            </span>
          </div>
        </div>
        <span class="doc-format-pill">
          <code-icon :size="14" aria-hidden="true" />
          <span>Markdown 原文</span>
        </span>
      </header>

      <div class="doc-editor-notices">
        <p
          :class="['doc-notice', synced ? 'doc-notice--ok' : 'doc-notice--warn']"
          role="status"
        >
          <check-circle-2 v-if="synced" :size="15" aria-hidden="true" />
          <info v-else :size="15" aria-hidden="true" />
          <span>{{ versionWarning(detail) }}</span>
        </p>

        <p v-if="detail.index_error" class="doc-alert doc-alert--risk" role="alert">
          <alert-circle :size="15" aria-hidden="true" />
          <span>上次构建失败：{{ detail.index_error }}。本资料暂不可检索；系统恢复后可重试。</span>
        </p>
      </div>

      <div class="doc-editor-box">
        <div class="doc-toolbar" role="toolbar" aria-label="Markdown 编辑快捷工具">
          <button
            type="button"
            class="doc-tool-btn"
            title="插入二级标题"
            aria-label="插入标题"
            :disabled="saving"
            @click="applyMarkdown('heading')"
          >
            <heading :size="14" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="doc-tool-btn"
            title="加粗选中内容"
            aria-label="加粗"
            :disabled="saving"
            @click="applyMarkdown('bold')"
          >
            <bold :size="14" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="doc-tool-btn"
            title="斜体选中内容"
            aria-label="斜体"
            :disabled="saving"
            @click="applyMarkdown('italic')"
          >
            <italic :size="14" aria-hidden="true" />
          </button>
          <span class="doc-tool-sep" aria-hidden="true"></span>
          <button
            type="button"
            class="doc-tool-btn"
            title="插入无序列表"
            aria-label="插入列表"
            :disabled="saving"
            @click="applyMarkdown('list')"
          >
            <list :size="14" aria-hidden="true" />
          </button>
          <span class="doc-toolbar-count">Markdown 源码 · 共 {{ draft.length }} 字符</span>
        </div>

        <textarea
          ref="textareaRef"
          class="doc-textarea"
          :value="draft"
          aria-label="Markdown 正文"
          rows="16"
          :disabled="saving"
          spellcheck="false"
          @input="onInput"
        ></textarea>
      </div>

      <div v-if="(saveNotice && !dirty) || saveError" class="doc-save-feedback">
        <p v-if="saveNotice && !dirty" class="doc-notice doc-notice--ok" role="status">
          <check-circle-2 :size="15" aria-hidden="true" />
          <span>{{ saveNotice }}</span>
        </p>
        <div v-if="saveError" class="doc-alert doc-alert--risk" role="alert">
          <div class="doc-alert-copy">
            <alert-circle :size="15" aria-hidden="true" />
            <span>保存失败：{{ saveError }}</span>
          </div>
          <button
            type="button"
            class="doc-btn doc-btn--sm"
            :disabled="saving"
            @click="emit('save')"
          >
            重试保存
          </button>
        </div>
      </div>

      <footer class="doc-editor-foot">
        <span :class="['doc-saved-hint', { 'is-dirty': dirty }]">
          <info v-if="dirty" :size="14" aria-hidden="true" />
          <check v-else :size="14" aria-hidden="true" />
          <span>{{ footerHint }}</span>
        </span>
        <div class="doc-editor-actions">
          <button
            type="button"
            class="doc-btn"
            :disabled="!dirty || saving"
            @click="emit('discard')"
          >
            <rotate-ccw :size="14" aria-hidden="true" />
            <span>放弃修改</span>
          </button>
          <button
            type="button"
            class="doc-btn doc-btn--primary"
            :disabled="saveDisabled"
            @click="emit('save')"
          >
            <save :size="15" aria-hidden="true" />
            <span>{{ saving ? '正在保存…' : '保存正文' }}</span>
          </button>
        </div>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.doc-editor-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.doc-editor-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 360px;
  padding: 36px 24px;
  text-align: center;
}

.doc-empty-icon {
  display: grid;
  place-items: center;
  width: 52px;
  height: 52px;
  margin-bottom: 4px;
  border: 1px solid #d5e8de;
  border-radius: 14px;
  background: #f2fbf6;
  color: var(--brand-700);
}

.doc-empty-title {
  margin: 0;
  color: var(--text-primary);
  font-size: 14.5px;
  font-weight: 650;
}

.doc-empty-sub {
  margin: 0;
  color: #6b8075;
  font-size: 12.5px;
}

.doc-editor-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid #e8efea;
}

.doc-editor-head-copy {
  min-width: 0;
}

.doc-editor-head-copy h2 {
  margin: 0;
  color: var(--text-primary);
  font-size: 16px;
  font-weight: 700;
  overflow-wrap: anywhere;
}

.doc-editor-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 6px;
  color: #6b8075;
  font-size: 12px;
}

.doc-sep {
  color: #b7c8be;
}

.doc-format-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 11px;
  border: 1px solid #dce7e1;
  border-radius: 8px;
  background: #f8faf9;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.doc-ver {
  padding: 2px 7px;
  border: 1px solid #dce6e0;
  border-radius: 5px;
  background: var(--surface);
  color: var(--text-secondary);
  font-size: 11.5px;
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

.doc-status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 21px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 700;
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

.doc-editor-notices {
  display: grid;
  gap: 10px;
  padding: 14px 20px 0;
}

.doc-notice {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  padding: 10px 13px;
  border: 1px solid transparent;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.5;
}

.doc-notice svg {
  flex: none;
  margin-top: 2px;
}

.doc-notice--warn {
  border-color: #ead6a9;
  border-left: 3px solid #c98f22;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.doc-notice--ok {
  border-color: #c6e3d5;
  border-left: 3px solid var(--brand-600);
  background: var(--success-bg);
  color: var(--success-text);
}

.doc-alert {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin: 0;
  padding: 10px 13px;
  border: 1px solid #efc9c1;
  border-radius: 9px;
  background: var(--risk-bg);
  color: var(--risk-text);
  font-size: 12.5px;
  line-height: 1.5;
}

.doc-alert-copy {
  display: flex;
  align-items: center;
  gap: 8px;
}

.doc-editor-box {
  padding: 14px 20px 0;
}

.doc-toolbar {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 38px;
  padding: 0 10px;
  border: 1px solid #dce6e0;
  border-bottom: 0;
  border-radius: 9px 9px 0 0;
  background: #f7faf8;
}

button.doc-tool-btn {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  min-height: 0;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
}

button.doc-tool-btn:hover:not(:disabled) {
  background: #e5efe9;
  color: var(--text-primary);
}

button.doc-tool-btn:disabled {
  background: transparent;
  color: #9bb0a5;
  cursor: not-allowed;
}

.doc-tool-sep {
  width: 1px;
  height: 16px;
  margin: 0 4px;
  background: #d5e2da;
}

.doc-toolbar-count {
  margin-left: auto;
  color: #72887d;
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.doc-textarea {
  display: block;
  width: 100%;
  min-width: 0;
  min-height: 310px;
  padding: 15px 17px;
  border: 1px solid #dce6e0;
  border-radius: 0 0 9px 9px;
  background: #fcfdfc;
  color: var(--text-primary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'PingFang SC', monospace;
  font-size: 13px;
  line-height: 1.75;
  resize: vertical;
  overflow-wrap: anywhere;
}

.doc-textarea:focus {
  outline: none;
  border-color: var(--brand-600);
  background: var(--surface);
  box-shadow: 0 0 0 3px rgb(3 178 103 / 12%);
}

.doc-textarea:disabled {
  background: var(--disabled-bg);
  color: var(--text-disabled);
  cursor: not-allowed;
}

.doc-save-feedback {
  display: grid;
  gap: 8px;
  padding: 12px 20px 0;
}

.doc-editor-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 14px 20px 18px;
}

.doc-saved-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #6b8075;
  font-size: 12px;
}

.doc-saved-hint svg {
  color: var(--brand-600);
}

.doc-saved-hint.is-dirty {
  color: var(--warning-text);
  font-weight: 600;
}

.doc-saved-hint.is-dirty svg {
  color: var(--warning-border);
}

.doc-editor-actions {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
}

button.doc-btn {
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

button.doc-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-800);
}

button.doc-btn.doc-btn--primary {
  border-color: var(--brand-700);
  background: var(--brand-700);
  color: #fff;
  box-shadow: 0 3px 10px rgb(2 128 74 / 18%);
}

button.doc-btn.doc-btn--primary:hover:not(:disabled) {
  border-color: var(--brand-800);
  background: var(--brand-800);
  color: #fff;
}

button.doc-btn.doc-btn--sm {
  min-height: 30px;
  padding: 0 12px;
  border-radius: 8px;
  font-size: 12px;
}

button.doc-btn:disabled,
button.doc-btn.doc-btn--primary:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  box-shadow: none;
  cursor: not-allowed;
}

@media (max-width: 600px) {
  .doc-editor-head,
  .doc-editor-notices,
  .doc-editor-box,
  .doc-save-feedback,
  .doc-editor-foot {
    padding-inline: 14px;
  }

  .doc-editor-actions {
    width: 100%;
  }

  .doc-editor-actions .doc-btn {
    flex: 1 1 120px;
  }
}
</style>
