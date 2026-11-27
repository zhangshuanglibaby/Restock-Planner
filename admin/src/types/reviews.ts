export type ReviewAction = 'confirm' | 'adjust' | 'needs_data';

export interface ReviewRow {
  id: number;
  batch_id: number;
  sku_code: string;
  action: ReviewAction;
  original_units: number | null;
  final_units: number | null;
  reason: string | null;
  operator_id: number;
  created_at: string;
  rule_snapshot?: { stock_days?: number; rule_version?: string };
}

export interface ReviewActionOption {
  value: ReviewAction;
  label: string;
}

export interface ReviewSearchPayload {
  sku: string;
  start: string;
  end: string;
}

export interface FormattedReviewTime {
  clock: string;
  zone: string;
}

export interface ReviewUnitsDelta {
  text: string;
  tone: 'up' | 'down';
}

export const REVIEW_PAGE_SIZE = 20;

export const REVIEW_ACTIONS: readonly ReviewActionOption[] = [
  { value: 'confirm', label: '已确认' },
  { value: 'adjust', label: '已调整' },
  { value: 'needs_data', label: '待补数据' }
] as const;

// 纯展示映射：将服务端动作枚举转换为运营可读的中文文案。
export function getReviewActionLabel(code: string): string {
  return REVIEW_ACTIONS.find((item) => item.value === code)?.label ?? code;
}

// 纯展示格式化：保持服务端实际保存的复核时刻，并按浏览器本地时区拆成日期时间与时区两行。
export function formatReviewDateTime(value: string): FormattedReviewTime {
  const timestamp = Date.parse(value);
  if (Number.isNaN(timestamp)) {
    return { clock: value, zone: '' };
  }
  const date = new Date(timestamp);
  const pad = (num: number): string => String(num).padStart(2, '0');
  const clock =
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? '+' : '-';
  const hours = Math.trunc(Math.abs(offsetMinutes) / 60);
  const mins = Math.abs(offsetMinutes) % 60;
  const zone = mins === 0 ? `UTC${sign}${hours}` : `UTC${sign}${hours}:${pad(mins)}`;
  return { clock, zone };
}

// 纯展示差值：仅对人工调整且原建议与最终量均存在的记录展示增减差值，不重算业务建议。
export function getReviewUnitsDelta(row: ReviewRow): ReviewUnitsDelta | null {
  if (row.action !== 'adjust' || row.original_units === null || row.final_units === null) {
    return null;
  }
  const diff = row.final_units - row.original_units;
  if (diff === 0) return null;
  return {
    text: diff > 0 ? `+${diff}` : String(diff),
    tone: diff > 0 ? 'up' : 'down'
  };
}
