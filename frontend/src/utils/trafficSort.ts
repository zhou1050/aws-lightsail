import type { Instance } from '../api/client'

export type TrafficSort = 'default' | 'used_desc' | 'used_asc' | 'remaining_asc' | 'ratio_desc' | 'allocation_ratio_desc'

export const trafficSortOptions: { value: TrafficSort; label: string }[] = [
  { value: 'default', label: '默认顺序' },
  { value: 'used_desc', label: '已用流量：从多到少' },
  { value: 'used_asc', label: '已用流量：从少到多' },
  { value: 'remaining_asc', label: '距门限剩余：从少到多' },
  { value: 'allocation_ratio_desc', label: '套餐使用占比：从高到低' },
  { value: 'ratio_desc', label: '门限使用比例：从高到低' },
]

export function trafficMetrics(row: Instance) {
  const total = row.traffic?.total_gb
  const used = typeof total === 'number' && Number.isFinite(total) && total >= 0 ? total : null
  const configured = row.monthly_limit_gb ?? row.traffic?.limit_gb
  const limit = typeof configured === 'number' && Number.isFinite(configured) && configured > 0 ? configured : null
  const remaining = used !== null && limit !== null ? limit - used : null
  const ratio = used !== null && limit !== null && Number.isFinite(used / limit) ? used / limit : null
  const allocation = row.monthly_transfer_gb
  const allocationRatio = used !== null && typeof allocation === 'number' && Number.isFinite(allocation) && allocation > 0 && Number.isFinite(used / allocation) ? used / allocation : null
  return { used, limit, remaining, ratio, allocationRatio }
}

export function sortTraffic(rows: Instance[], mode: TrafficSort): Instance[] {
  if (mode === 'default') return rows
  const metrics = new Map(rows.map((row) => [row, trafficMetrics(row)]))
  const key = mode === 'allocation_ratio_desc' ? 'allocationRatio' : mode === 'remaining_asc' ? 'remaining' : mode === 'ratio_desc' ? 'ratio' : 'used'
  const direction = mode === 'used_desc' || mode === 'ratio_desc' || mode === 'allocation_ratio_desc' ? -1 : 1
  return [...rows].sort((a, b) => {
    const left = metrics.get(a)![key]
    const right = metrics.get(b)![key]
    if (left === null) return right === null ? 0 : 1
    if (right === null) return -1
    return (left - right) * direction
  })
}
