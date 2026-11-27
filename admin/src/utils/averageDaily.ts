// 列表与详情共用日均展示口径；服务端仍以未取整原值计算风险和建议量。
interface AverageDailySource {
  average_daily_units_display_2dp?: string | null
  average_daily_units_raw?: string | null
  average_daily_units_display?: number | null
}

export function displayAverageDaily(source: AverageDailySource): string | null {
  const formatted = source.average_daily_units_display_2dp
  if (typeof formatted === 'string' && /^\d+\.\d{2}$/.test(formatted)) return formatted

  const match = /^(\d+)(?:\/(\d+))?$/.exec(source.average_daily_units_raw ?? '')
  if (match) {
    const denominator = BigInt(match[2] ?? '1')
    if (denominator > 0n) {
      const hundredths = (BigInt(match[1]) * 200n + denominator) / (2n * denominator)
      return `${hundredths / 100n}.${String(hundredths % 100n).padStart(2, '0')}`
    }
  }

  const legacy = source.average_daily_units_display
  return typeof legacy === 'number' && Number.isFinite(legacy) ? legacy.toFixed(2) : null
}
