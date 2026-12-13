import type { Instance } from '../api/client'
export type LimitInput = { limit_mode: 'gb' | 'percent'; monthly_limit_gb?: number; limit_percent?: number; auto_stop_on_limit: boolean }
export function limitSettings(row: Instance, input: LimitInput) {
  let limit = input.monthly_limit_gb
  if (input.limit_mode === 'percent') {
    const total = row.monthly_transfer_gb, percent = input.limit_percent
    if (typeof total !== 'number' || !Number.isFinite(total) || total <= 0) throw new Error('月总流量未知，无法计算百分比门限')
    if (typeof percent !== 'number' || !Number.isFinite(percent) || percent < 1 || percent > 100) throw new Error('请输入 1–100 的百分比')
    // Round down so the saved threshold never exceeds the chosen percentage.
    limit = Math.floor(total * percent * 100) / 10000
  }
  if (typeof limit !== 'number' || !Number.isFinite(limit) || limit <= 0) throw new Error('请输入有效的流量门限')
  return { monthly_limit_gb: limit, auto_stop_on_limit: input.auto_stop_on_limit === true }
}
