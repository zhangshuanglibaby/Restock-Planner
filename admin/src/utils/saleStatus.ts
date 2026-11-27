const saleStatusNames: Record<string, string> = {
  normal: '正常在售',
  preorder: '预售',
  discontinued: '已停售',
  season_end: '季末',
  promotion_impact: '促销影响'
}

export function saleStatusLabel(status: string): string {
  return saleStatusNames[status] ?? '未知经营状态'
}

export function decisionWarningText(warning: { code: string; message: string }, saleStatus: string): string {
  return warning.code === 'SPECIAL_SALE_STATUS'
    ? `经营状态为${saleStatusLabel(saleStatus)}，请人工核查`
    : warning.message
}
