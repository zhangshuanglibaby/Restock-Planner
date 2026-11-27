<script setup lang="ts">
import { ref, watch } from 'vue';
import { AlertCircle, FileUp, Save, X } from '@lucide/vue';

interface Props {
  open: boolean;
  submitting: boolean;
  error: string;
}

const props = withDefaults(defineProps<Props>(), { open: false, submitting: false, error: '' });
const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'submit', file: File): void;
}>();
const input = ref<HTMLInputElement | null>(null);
const file = ref<File | null>(null);
const localError = ref('');
const dragging = ref(false);

watch(() => props.open, (open) => {
  if (open) return;
  file.value = null;
  localError.value = '';
  if (input.value) input.value.value = '';
});

function chooseFile(candidate: File | null): void {
  localError.value = '';
  file.value = null;
  if (!candidate) return;
  if (!/\.md$/i.test(candidate.name)) {
    localError.value = '请选择 .md 格式的 Markdown 文件';
  } else if (candidate.size > 256 * 1024) {
    localError.value = 'Markdown 文件不能超过 256 KiB';
  } else {
    file.value = candidate;
  }
}

function onDrop(event: DragEvent): void {
  dragging.value = false;
  chooseFile(event.dataTransfer?.files?.[0] ?? null);
}

function handleClose(): void {
  if (!props.submitting) emit('close');
}

function submit(): void {
  if (file.value && !props.submitting) emit('submit', file.value);
  else if (!file.value) localError.value = '请先选择一份 .md 文件';
}
</script>

<template>
  <div v-if="open" class="doc-modal-mask" role="dialog" aria-modal="true" aria-labelledby="create-doc-title" @click.self="handleClose" @keydown.esc="handleClose">
    <form class="workspace-card doc-modal" @submit.prevent="submit">
      <header class="doc-modal-head">
        <div>
          <h2 id="create-doc-title">上传 Markdown 资料</h2>
          <p>上传后自动保存并建立索引，完成后 AI 即可检索；无需手动发布。</p>
        </div>
        <button type="button" class="doc-modal-close" aria-label="关闭弹窗" :disabled="submitting" @click="handleClose"><x :size="16" aria-hidden="true" /></button>
      </header>
      <div class="doc-modal-body">
        <input ref="input" class="doc-file-input" type="file" accept=".md,text/markdown" aria-label="选择 Markdown 文件" :disabled="submitting" @change="chooseFile(($event.target as HTMLInputElement).files?.[0] ?? null)" />
        <button type="button" :class="['doc-upload-zone', { 'is-dragging': dragging }]" :disabled="submitting" @click="input?.click()" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="onDrop">
          <file-up :size="32" aria-hidden="true" />
          <strong>{{ file ? file.name : '选择或拖入 .md 文件' }}</strong>
          <span>{{ file ? `${(file.size / 1024).toFixed(1)} KiB · 点击可更换` : '自动使用文件名作为标题 · UTF-8 文本 · 最大 256 KiB' }}</span>
        </button>
        <p v-if="localError || error" class="doc-modal-error" role="alert"><alert-circle :size="15" aria-hidden="true" />{{ localError || error }}</p>
      </div>
      <footer class="doc-modal-foot">
        <button type="button" class="doc-btn" :disabled="submitting" @click="handleClose">取消</button>
        <button type="submit" class="doc-btn doc-btn--primary" :disabled="submitting || !file"><save :size="15" aria-hidden="true" />{{ submitting ? '正在上传…' : '上传并自动建立索引' }}</button>
      </footer>
    </form>
  </div>
</template>

<style scoped>
.doc-modal-mask { position: fixed; inset: 0; z-index: 40; display: flex; align-items: center; justify-content: center; padding: 16px; background: rgb(10 30 20 / 38%); }
.doc-modal { width: min(600px, 100%); max-height: calc(100dvh - 32px); display: flex; flex-direction: column; box-shadow: 0 24px 64px rgb(0 28 16 / 24%); }
.doc-modal-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 20px 22px 16px; border-bottom: 1px solid #e8efea; }
.doc-modal-head h2 { margin: 0; color: var(--text-primary); font-size: 17px; font-weight: 700; }
.doc-modal-head p { margin: 5px 0 0; color: #6b8075; font-size: 12px; line-height: 1.6; }
button.doc-modal-close { display: grid; place-items: center; flex: none; width: 32px; height: 32px; min-height: 0; padding: 0; border: 1px solid #dce6e0; border-radius: 8px; background: var(--surface); color: var(--text-secondary); }
button.doc-modal-close:hover:not(:disabled) { border-color: var(--brand-600); color: var(--brand-800); }
.doc-modal-body { display: grid; gap: 14px; padding: 22px; }
.doc-file-input { position: absolute; width: 1px; height: 1px; opacity: 0; }
.doc-upload-zone { width: 100%; min-height: 180px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 22px; border: 2px dashed #bce3cf; border-radius: 14px; background: #f5fbf8; color: var(--brand-700); cursor: pointer; text-align: center; overflow-wrap: anywhere; }
.doc-upload-zone:hover:not(:disabled), .doc-upload-zone.is-dragging { border-color: var(--brand-600); background: #e9fbf2; }
.doc-upload-zone strong { color: var(--text-primary); font-size: 15px; }
.doc-upload-zone span { color: var(--text-secondary); font-size: 12px; line-height: 1.6; }
.doc-modal-error { display: flex; align-items: center; gap: 8px; margin: 0; padding: 10px 12px; border: 1px solid #efc9c1; border-radius: 9px; background: var(--risk-bg); color: var(--risk-text); font-size: 12.5px; }
.doc-modal-foot { display: flex; justify-content: flex-end; gap: 10px; padding: 14px 22px 18px; border-top: 1px solid #e8efea; background: #fafdfb; }
button.doc-btn { display: inline-flex; align-items: center; gap: 6px; min-height: 38px; padding: 0 16px; border: 1px solid #d5e2da; border-radius: 10px; background: var(--surface); color: var(--text-primary); font-size: 13px; font-weight: 650; cursor: pointer; }
button.doc-btn.doc-btn--primary { border-color: var(--brand-700); background: var(--brand-700); color: #fff; }
button.doc-btn:disabled { opacity: .55; cursor: not-allowed; }
</style>
