<script setup lang="ts">
import { ArrowRight, FilePlus2, Plus } from '@lucide/vue';

const emit = defineEmits<{
  (e: 'create'): void;
}>();
</script>

<template>
  <div class="doc-empty-guide">
    <section class="workspace-card doc-empty-hero" aria-label="空库引导">
      <div class="doc-empty-art" aria-hidden="true">
        <file-plus-2 :size="40" :stroke-width="1.6" />
      </div>
      <h2>还没有登记业务资料</h2>
      <p>
        上传 .md 文件后系统会自动建立索引；完成后 AI 就能在决策详情中引用已激活的资料。
      </p>

      <div class="doc-empty-flow" aria-label="使用步骤">
        <span class="doc-flow-node"><b>1</b>上传 .md 文档</span>
        <arrow-right :size="15" class="doc-flow-arrow" aria-hidden="true" />
        <span class="doc-flow-node"><b>2</b>自动建立索引</span>
        <arrow-right :size="15" class="doc-flow-arrow" aria-hidden="true" />
        <span class="doc-flow-node"><b>3</b>AI 检索验证</span>
      </div>

      <button type="button" class="doc-empty-cta" @click="emit('create')">
        <plus :size="16" aria-hidden="true" />
        <span>上传第一份资料</span>
      </button>
    </section>
  </div>
</template>

<style scoped>
.doc-empty-guide {
  display: grid;
  gap: 16px;
}

.doc-empty-hero {
  padding: 40px 24px 36px;
  text-align: center;
}

.doc-empty-art {
  display: grid;
  place-items: center;
  width: 92px;
  height: 92px;
  margin: 0 auto 16px;
  border: 1px dashed #bce3cf;
  border-radius: 50%;
  background: radial-gradient(circle at 50% 45%, #e9fbf2, #f4fbf7 70%);
  color: var(--brand-700);
}

.doc-empty-hero h2 {
  margin: 0 0 8px;
  color: var(--text-primary);
  font-size: 19px;
  font-weight: 700;
}

.doc-empty-hero p {
  max-width: 520px;
  margin: 0 auto;
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.doc-empty-flow {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 10px;
  margin: 22px 0 24px;
}

.doc-flow-node {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 13px;
  border: 1px solid #e2ece6;
  border-radius: 9px;
  background: #f7faf8;
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 600;
}

.doc-flow-node b {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #e9fbf2;
  color: var(--brand-800);
  font-size: 11px;
}

.doc-flow-arrow {
  color: #899f93;
}

button.doc-empty-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-height: 44px;
  padding: 0 22px;
  border: 1px solid var(--brand-700);
  border-radius: 10px;
  background: var(--brand-700);
  color: #fff;
  font-size: 14px;
  font-weight: 650;
  box-shadow: 0 3px 10px rgb(2 128 74 / 20%);
  cursor: pointer;
}

button.doc-empty-cta:hover {
  border-color: var(--brand-800);
  background: var(--brand-800);
  color: #fff;
}

@media (max-width: 560px) {
  .doc-empty-hero {
    padding: 28px 16px;
  }
}
</style>
