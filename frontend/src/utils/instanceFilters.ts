import type { Instance } from '../api/client'
export type FilterKey = 'credential' | 'region' | 'state' | 'login' | 'firewall' | 'monitor' | 'ip' | 'system' | 'hardware'
export type DeviceFilters = Record<FilterKey, string> & { search: string }
export function hardwareLabel(row: Instance): string {
  const cpu = row.cpu_count, ram = row.ram_size_gb
  return typeof cpu === 'number' && Number.isFinite(cpu) && cpu > 0 && typeof ram === 'number' && Number.isFinite(ram) && ram > 0
    ? `${cpu}C${ram}G` : 'unknown'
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
