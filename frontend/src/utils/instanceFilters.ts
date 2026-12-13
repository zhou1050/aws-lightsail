import type { Instance } from '../api/client'
export type FilterKey = 'credential' | 'region' | 'state' | 'login' | 'firewall' | 'monitor' | 'ip' | 'system' | 'hardware' | 'used' | 'monthly' | 'policy'
export type DeviceFilters = Record<FilterKey, string> & { search: string }
export function hardwareLabel(row: Instance): string {
  const cpu = row.cpu_count, ram = row.ram_size_gb
  return typeof cpu === 'number' && Number.isFinite(cpu) && cpu > 0 && typeof ram === 'number' && Number.isFinite(ram) && ram > 0
    ? `${cpu}C${ram}G` : 'unknown'
}
export function allocationUsage(row: Instance) {
  const used = row.traffic?.total_gb, total = row.monthly_transfer_gb
  const ratio = typeof used === 'number' && Number.isFinite(used) && used >= 0 &&
    typeof total === 'number' && Number.isFinite(total) && total > 0 && Number.isFinite(used / total) ? used / total : null
  const status = ratio === null ? 'unknown' : ratio >= 1 ? 'exceeded' : ratio >= .95 ? 'risk' : ratio >= .8 ? 'warning' : 'normal'
  return { ratio, status }
}
export function filterValue(row: Instance, key: FilterKey): string {
  switch (key) {
    case 'credential': return String(row.credential_id ?? 'unknown')
    case 'region': return row.region
    case 'state': return row.state
    case 'login': return row.login_status || 'unchecked'
    case 'firewall': return row.firewall_error ? 'error' : row.firewall_all_open === true ? 'open' : row.firewall_all_open === false ? 'closed' : 'unchecked'
    case 'monitor': return row.monitor_status || 'disabled'
    case 'ip': return !row.public_ip ? 'none' : row.is_static_ip ? 'static' : 'dynamic'
    case 'hardware': return hardwareLabel(row)
    case 'used': return allocationUsage(row).status
    case 'monthly': return typeof row.monthly_transfer_gb === 'number' && Number.isFinite(row.monthly_transfer_gb) && row.monthly_transfer_gb > 0 ? String(row.monthly_transfer_gb) : 'unknown'
    case 'policy': {
      const limit = row.monthly_limit_gb ?? row.traffic?.limit_gb
      return typeof limit !== 'number' || !Number.isFinite(limit) || limit <= 0 ? 'unset' : row.auto_stop_on_limit ? 'stop' : 'alert'
    }
    case 'system': return row.blueprint_id || 'unknown'
  }
}
export function filterDevices(rows: Instance[], filters: DeviceFilters, except?: FilterKey): Instance[] {
  const query = filters.search.trim().toLowerCase()
  return rows.filter((row) =>
    (Object.keys(filters) as (FilterKey | 'search')[]).every((key) => key === 'search' || key === except || filters[key] === 'all' || filterValue(row, key) === filters[key]) &&
    [row.name, row.public_ip, row.note].some((value) => value?.toLowerCase().includes(query)),
  )
}
/** Counts honor every other active condition, allowing alternatives within this column. */
export function facetCounts(rows: Instance[], filters: DeviceFilters, key: FilterKey): Map<string, number> {
  const counts = new Map<string, number>()
  for (const row of filterDevices(rows, filters, key)) {
    const value = filterValue(row, key)
    counts.set(value, (counts.get(value) || 0) + 1)
  }
  return counts
}
