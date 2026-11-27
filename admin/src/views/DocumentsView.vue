<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router';
import { RefreshCw } from '@lucide/vue';
import { ApiError, apiPageRequest, apiRequest } from '../api/client';
import {
  DOCUMENT_PAGE_SIZE,
  type BuildTask,
  type DocumentDetail,
  type DocumentRow,
  type SearchResult
} from '../types/documents';
import DocumentOverviewBar from '../components/documents/DocumentOverviewBar.vue';
import DocumentDirectoryCard from '../components/documents/DocumentDirectoryCard.vue';
import DocumentEditorCard from '../components/documents/DocumentEditorCard.vue';
import DocumentSearchCard from '../components/documents/DocumentSearchCard.vue';
import DocumentEmptyGuide from '../components/documents/DocumentEmptyGuide.vue';
import DocumentCreateModal from '../components/documents/DocumentCreateModal.vue';

const route = useRoute();
const router = useRouter();

const rows = ref<DocumentRow[]>([]);
const total = ref(0);
const listLoading = ref(false);
const listError = ref('');

const detail = ref<DocumentDetail | null>(null);
const draft = ref('');
const detailLoading = ref(false);
const detailError = ref('');
const saving = ref(false);
const saveError = ref('');
const saveNotice = ref('');

const creating = ref(false);
const creatingRequest = ref(false);
const createError = ref('');

const building = ref(false);
const indexStatusLoading = ref(true);
const buildTask = ref<BuildTask | null>(null);
const buildError = ref('');

const searchQuery = ref('');
const lastSearchedQuery = ref('');
const searchResult = ref<SearchResult | null>(null);
const searchError = ref('');
const searching = ref(false);

// 用请求代际编号丢弃切换文档、翻页或离开页面后的迟到响应。
let searchGeneration = 0;
let listGeneration = 0;
let detailGeneration = 0;
let pollGeneration = 0;
let pollTimer: ReturnType<typeof setTimeout> | undefined;

const page = computed(() => {
  const num = Number(route.query.page ?? 1);
  return Number.isSafeInteger(num) && num > 0 ? num : 1;
});

const selectedId = computed(() => {
  const value = route.params.documentId;
  return typeof value === 'string' && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value))
    ? Number(value)
    : null;
});

const maxPage = computed(() => Math.max(1, Math.ceil(total.value / DOCUMENT_PAGE_SIZE)));

const dirty = computed(() => detail.value !== null && draft.value !== detail.value.content);

const hasBuilding = computed(() => rows.value.some((row) => row.index_status === 'building' || row.index_status === 'queued'));

const activeBuilding = computed(() => indexStatusLoading.value || buildTask.value?.status === 'building' || buildTask.value?.status === 'queued' || hasBuilding.value);

const activeDocsCount = computed(() => rows.value.filter((row) => row.index_status === 'updated' && row.active_index_version === row.text_version).length);

// 仅在确认服务端为空库且未直接访问某篇文档地址时，展示空库引导视图。
const isEmptyLibrary = computed(
  () =>
    !listLoading.value &&
    !listError.value &&
    total.value === 0 &&
    rows.value.length === 0 &&
    selectedId.value === null &&
    !route.params.documentId
);

function getErrorMessage(cause: unknown, fallback: string): string {
  return cause instanceof ApiError ? cause.message : fallback;
}

function stopPolling(): void {
  pollGeneration += 1;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = undefined;
}

function schedulePoll(): void {
  if (pollTimer || (buildTask.value?.status !== 'queued' && buildTask.value?.status !== 'building')) return;
  const version = pollGeneration;
  pollTimer = setTimeout(() => {
    pollTimer = undefined;
    if (version === pollGeneration) void poll();
  }, 1500);
}

function clearSearch(): void {
  searchGeneration += 1;
  searchResult.value = null;
  searchError.value = '';
  lastSearchedQuery.value = '';
}

async function loadList(background = false): Promise<void> {
  const version = ++listGeneration;
  if (!background) {
    listLoading.value = true;
    listError.value = '';
  }
  try {
    const result = await apiPageRequest<{ items: DocumentRow[] }>(
      `/api/documents?page=${page.value}&page_size=${DOCUMENT_PAGE_SIZE}`
    );
    if (version !== listGeneration) return;
    if (!Array.isArray(result.data.items)) {
      throw new ApiError(200, 'INVALID_RESPONSE', '资料列表格式不正确，请重试', null);
    }
    rows.value = result.data.items;
    total.value = result.total;
    const current = detail.value;
    if (background && current && !saving.value) {
      const row = result.data.items.find((item) => item.id === current.id);
      if (row && row.text_version === current.text_version) detail.value = { ...current, ...row };
    }
  } catch (cause) {
    if (version === listGeneration) {
      if (background) buildError.value = `刷新资料状态失败：${getErrorMessage(cause, '请稍后重试')}`;
      else listError.value = getErrorMessage(cause, '资料列表加载失败，请重试');
    }
  } finally {
    if (version === listGeneration && !background) listLoading.value = false;
  }
}

async function loadDetail(): Promise<void> {
  const version = ++detailGeneration;
  detail.value = null;
  draft.value = '';
  saveNotice.value = '';
  saveError.value = '';
  detailError.value = '';
  if (selectedId.value === null) {
    if (route.params.documentId) detailError.value = '文档编号无效，请从列表选择资料';
    return;
  }
  detailLoading.value = true;
  try {
    const result = await apiRequest<DocumentDetail>(`/api/documents/${selectedId.value}`);
    if (version !== detailGeneration) return;
    detail.value = result;
    draft.value = result.content;
  } catch (cause) {
    if (version === detailGeneration) {
      detailError.value = getErrorMessage(cause, '读取文档失败，请重试');
    }
  } finally {
    if (version === detailGeneration) detailLoading.value = false;
  }
}

async function refresh(): Promise<void> {
  if (dirty.value && !window.confirm('未保存的修改会丢失，确定重新读取吗？')) return;
  await Promise.all([loadList(), loadDetail(), loadBuildStatus()]);
}

function discardChanges(): void {
  if (!detail.value || saving.value) return;
  draft.value = detail.value.content;
  saveError.value = '';
}

/* 保存后服务端自动排队；索引未完成前不使用该资料的旧版本。 */
async function save(): Promise<void> {
  const current = detail.value;
  if (!current || !dirty.value || saving.value) return;
  const submitted = draft.value;
  clearSearch();
  const version = detailGeneration;
  saving.value = true;
  saveError.value = '';
  saveNotice.value = '';
  try {
    const result = await apiRequest<DocumentDetail>(`/api/documents/${current.id}`, {
      method: 'PUT',
      body: JSON.stringify({ content: submitted })
    });
    if (version !== detailGeneration) return;
    detail.value = result;
    draft.value = result.content;
    saveNotice.value = '正文已保存，系统正在自动建立索引。';
    await Promise.all([loadList(true), loadBuildStatus()]);
  } catch (cause) {
    if (version === detailGeneration) {
      saveError.value = getErrorMessage(cause, '保存失败，修改内容仍在页面中，请重试');
    }
  } finally {
    saving.value = false;
  }
}

function openCreateModal(): void {
  if (creatingRequest.value) return;
  createError.value = '';
  creating.value = true;
}

async function uploadDocument(file: File): Promise<void> {
  if (creatingRequest.value) return;
  createError.value = '';
  creatingRequest.value = true;
  try {
    const data = new FormData();
    data.append('file', file);
    const result = await apiRequest<DocumentDetail>('/api/documents/upload', { method: 'POST', body: data }, 30000);
    clearSearch();
    creating.value = false;
    await router.push({ name: 'document-detail', params: { documentId: result.id }, query: { page: 1 } });
    await Promise.all([loadList(true), loadBuildStatus()]);
  } catch (cause) {
    createError.value = getErrorMessage(cause, '上传失败，请检查 .md 文件后重试');
  } finally {
    creatingRequest.value = false;
  }
}

async function loadBuildStatus(): Promise<void> {
  const version = pollGeneration;
  try {
    const task = await apiRequest<BuildTask | null>('/api/documents/reindex/current');
    if (version !== pollGeneration) return;
    buildTask.value = task;
    buildError.value = task?.status === 'failed' ? (task.error || '建立索引失败，请重试') : '';
  } catch (cause) {
    if (version === pollGeneration) buildError.value = `读取索引状态失败：${getErrorMessage(cause, '请稍后重试')}`;
  } finally {
    if (version === pollGeneration) {
      indexStatusLoading.value = false;
      schedulePoll();
    }
  }
}

async function poll(): Promise<void> {
  const version = pollGeneration;
  await loadBuildStatus();
  if (version !== pollGeneration) return;
  await loadList(true);
}

async function reindex(): Promise<void> {
  if (building.value || activeBuilding.value || saving.value || creatingRequest.value || dirty.value) return;
  stopPolling();
  clearSearch();
  building.value = true;
  buildError.value = '';
  try {
    buildTask.value = await apiRequest<BuildTask>('/api/documents/reindex', { method: 'POST' });
    await Promise.all([loadList(true), loadBuildStatus()]);
  } catch (cause) {
    buildError.value = `重试失败：${getErrorMessage(cause, '请稍后刷新状态')}`;
  } finally {
    building.value = false;
    schedulePoll();
  }
}

async function search(): Promise<void> {
  const query = searchQuery.value.trim();
  if (query.length < 2 || query.length > 200 || searching.value) {
    if (query.length < 2 || query.length > 200) {
      searchError.value = '请输入 2 至 200 个字符的检索词';
    }
    return;
  }
  const version = ++searchGeneration;
  searching.value = true;
  searchError.value = '';
  searchResult.value = null;
  try {
    const result = await apiRequest<SearchResult>(
      `/api/documents/search?q=${encodeURIComponent(query)}`
    );
    if (version === searchGeneration) {
      lastSearchedQuery.value = query;
      searchResult.value = result;
    }
  } catch (cause) {
    if (version === searchGeneration) {
      searchError.value = getErrorMessage(cause, '检索失败，请重试');
    }
  } finally {
    if (version === searchGeneration) searching.value = false;
  }
}

function goToPage(num: number): void {
  void router.push({ name: 'documents', query: { page: num } });
}

function beforeUnload(event: BeforeUnloadEvent): void {
  if (!dirty.value) return;
  event.preventDefault();
  event.returnValue = '';
}

onBeforeRouteUpdate(() => {
  if (dirty.value && !window.confirm('正文尚未保存，确定离开当前文档吗？')) return false;
});

onBeforeRouteLeave(() => {
  if (dirty.value && !window.confirm('正文尚未保存，确定离开当前文档吗？')) return false;
});

watch(page, () => {
  stopPolling();
  void Promise.all([loadList(), loadBuildStatus()]);
});

watch(selectedId, () => {
  void loadDetail();
});

onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload);
  void loadList();
  void loadDetail();
  void loadBuildStatus();
});

onUnmounted(() => {
  window.removeEventListener('beforeunload', beforeUnload);
  stopPolling();
  listGeneration += 1;
  detailGeneration += 1;
});
</script>

<template>
  <section class="workspace-panel documents-page" aria-labelledby="documents-title">
    <header class="documents-head">
      <div class="documents-head-copy">
        <p class="documents-crumb">知识管理 <span>/</span> <span>业务资料</span></p>
        <h1 id="documents-title">业务资料</h1>
        <p class="muted">
          查看和维护 Markdown 原文；上传或保存后系统自动建立索引，完成后 AI 才能检索新内容。
        </p>
      </div>
      <div class="documents-head-actions">
        <button
          type="button"
          class="doc-refresh-btn"
          :disabled="listLoading || detailLoading"
          @click="refresh"
        >
          <refresh-cw
            :size="15"
            :class="{ 'is-spinning': listLoading || detailLoading }"
            aria-hidden="true"
          />
          <span>刷新资料状态</span>
        </button>
      </div>
    </header>

    <document-overview-bar
      :rows="rows"
      :total="total"
      :detail="detail"
      :dirty="dirty"
      :building="building"
      :active-building="activeBuilding"
      :saving="saving"
      :creating-request="creatingRequest"
      :build-task="buildTask"
      :build-error="buildError"
      :list-loading="listLoading"
      @reindex="reindex"
      @create="openCreateModal()"
      @poll="poll"
    />

    <document-empty-guide v-if="isEmptyLibrary" class="documents-main" @create="openCreateModal" />

    <div v-else class="documents-grid documents-main">
      <document-directory-card
        :rows="rows"
        :total="total"
        :page="page"
        :max-page="maxPage"
        :selected-id="selectedId"
        :loading="listLoading"
        :error="listError"
        @create="openCreateModal()"
        @retry="loadList"
        @go-page="goToPage"
      />

      <document-editor-card
        :detail="detail"
        :draft="draft"
        :selected-id="selectedId"
        :loading="detailLoading"
        :error="detailError"
        :dirty="dirty"
        :saving="saving"
        :active-building="activeBuilding"
        :save-error="saveError"
        :save-notice="saveNotice"
        @update:draft="draft = $event"
        @save="save"
        @discard="discardChanges"
        @retry-load="loadDetail"
      />
    </div>

    <document-search-card
      :query="searchQuery"
      :last-searched-query="lastSearchedQuery"
      :result="searchResult"
      :error="searchError"
      :searching="searching"
      :active-docs-count="activeDocsCount"
      @update:query="searchQuery = $event"
      @search="search"
    />

    <p class="documents-footnote">
      上传或保存正文后会自动排队建立索引；处理期间及失败时变更中的资料不可检索，成功激活后才可供 AI 引用。
    </p>

    <document-create-modal
      :open="creating"
      :submitting="creatingRequest"
      :error="createError"
      @close="creating = false"
      @submit="uploadDocument"
    />
  </section>
</template>

<style scoped>
.documents-page {
  min-width: 0;
}

.documents-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
  margin-bottom: 18px;
}

.documents-head-copy {
  min-width: 0;
}

.documents-crumb {
  margin: 0 0 6px;
  color: #72887d;
  font-size: 12.5px;
}

.documents-crumb span {
  color: var(--text-secondary);
}

.documents-head-copy h1 {
  margin: 0;
  font-size: clamp(1.5rem, 2.4vw, 1.85rem);
  line-height: 1.25;
}

.documents-head-copy .muted {
  margin: 6px 0 0;
  font-size: 13px;
}

.documents-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

button.doc-refresh-btn {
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

button.doc-refresh-btn:hover:not(:disabled) {
  border-color: var(--brand-600);
  background: #f1fbf6;
  color: var(--brand-800);
}

button.doc-refresh-btn:disabled {
  border-color: #e2ebe6;
  background: var(--disabled-bg);
  color: var(--text-disabled);
  cursor: not-allowed;
}

.documents-main {
  margin-top: 16px;
}

.documents-grid {
  display: grid;
  grid-template-columns: minmax(300px, 1fr) minmax(0, 1.66fr);
  align-items: start;
  gap: 16px;
}

.documents-footnote {
  margin: 16px 2px 0;
  color: #72887d;
  font-size: 12px;
  line-height: 1.6;
}

.is-spinning {
  animation: doc-head-spin 1.1s linear infinite;
}

@keyframes doc-head-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1024px) {
  .documents-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 600px) {
  .documents-head {
    align-items: flex-start;
  }
}

@media (prefers-reduced-motion: reduce) {
  .is-spinning {
    animation: none;
  }
}
</style>
