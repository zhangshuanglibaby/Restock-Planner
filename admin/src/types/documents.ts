// 业务资料模块的共享类型与纯展示辅助函数。

export interface DocumentRow {
  id: number;
  category: string;
  title: string;
  text_version: number;
  active_index_version: number | null;
  index_status: string;
  index_error: string | null;
  updated_at: string;
}

export interface DocumentDetail extends DocumentRow {
  content: string;
}

export interface SearchHit {
  document_id: number;
  title: string;
  heading: string;
  position: number;
  content: string;
  text_version: number;
  index_version: number;
}

export interface SearchResult {
  status: 'unbuilt' | 'no_evidence' | 'embedding_unavailable' | 'ok';
  items: SearchHit[];
}

export interface BuildTask {
  id: number;
  status: 'queued' | 'building' | 'updated' | 'failed';
  error: string | null;
  document_count: number;
  completed_count: number;
  finished_at?: string | null;
}

export type StatusTone = 'ok' | 'warn' | 'risk' | 'muted' | 'building';

export const DOCUMENT_PAGE_SIZE = 5;

const STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  unbuilt: '未建',
  building: '构建中',
  updated: '已更新',
  failed: '失败',
  pending_rebuild: '等待自动处理'
};

export function statusName(value: string): string {
  return STATUS_LABELS[value] ?? `未知状态（${value}）`;
}

export function statusTone(value: string): StatusTone {
  if (value === 'updated') return 'ok';
  if (value === 'pending_rebuild') return 'warn';
  if (value === 'failed') return 'risk';
  if (value === 'building' || value === 'queued') return 'building';
  return 'muted';
}

// 明确向维护者说明当前 AI 实际引用的索引版本，不把正文保存误报为检索生效。
export function versionWarning(row: DocumentRow): string {
  if (row.active_index_version === null) {
    if (row.index_status === 'failed') return '首次建立索引失败；这份资料暂不可供 AI 引用。';
    if (row.index_status === 'unbuilt' || row.index_status === 'pending_rebuild') return '这份资料尚未建立索引；可点击“重试索引”。';
    return '正在自动建立索引；成功后 AI 才能引用这份资料。';
  }
  if (row.index_status === 'failed') {
    return `第 ${row.text_version} 版索引建立失败；AI 不会引用这份资料的旧版。`;
  }
  if (row.active_index_version !== row.text_version || row.index_status !== 'updated') {
    return `第 ${row.text_version} 版正在等待索引完成；此期间 AI 不会引用这份资料的旧版。`;
  }
  return `当前 AI 使用已激活的第 ${row.active_index_version} 版索引。`;
}

export function isDocumentSynced(row: DocumentRow): boolean {
  return (
    row.active_index_version !== null &&
    row.active_index_version === row.text_version &&
    row.index_status === 'updated'
  );
}

function pad2(num: number): string {
  return String(num).padStart(2, '0');
}

export function formatTime(value: string): string {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return value;
  const date = new Date(time);
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export function formatShortTime(value: string): string {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return value;
  const date = new Date(time);
  return `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export function formatClockAndDate(value: string | null): { clock: string; dateHint: string } {
  if (!value) {
    return { clock: '—', dateHint: '暂无更新记录' };
  }
  const time = Date.parse(value);
  if (Number.isNaN(time)) {
    return { clock: value, dateHint: '服务端时间' };
  }
  const date = new Date(time);
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? '+' : '-';
  const zone = `UTC${sign}${Math.trunc(Math.abs(offsetMinutes) / 60)}`;
  return {
    clock: `${pad2(date.getHours())}:${pad2(date.getMinutes())}`,
    dateHint: `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} · ${zone}`
  };
}
