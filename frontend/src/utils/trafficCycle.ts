/** Platform traffic and configured limits use UTC calendar months. */
export function trafficCycle(now: Date = new Date()) {
  const year = now.getUTCFullYear(), month = now.getUTCMonth()
  const reset = new Date(Date.UTC(year, month + 1, 1))
  const beijing = new Date(reset.getTime() + 8 * 3600000)
  return {
    month: `${year}-${String(month + 1).padStart(2, '0')}`,
    resetIso: reset.toISOString(),
    resetBeijing: `${beijing.getUTCFullYear()}-${String(beijing.getUTCMonth() + 1).padStart(2, '0')}-01 08:00`,
    remainingHours: Math.max(0, Math.ceil((reset.getTime() - now.getTime()) / 3600000)),
  }
}
