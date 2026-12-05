import { monitorStatusMeta } from './status'

interface DeviceStatus {
  login_status?: string
  login_message?: string | null
  monitor_status?: string
  monitor_message?: string | null
}

const abnormalMonitorStatuses = new Set([
  'blocked', 'service_down', 'panel_down', 'error', 'external_alert',
  'suspect', 'signal_mismatch', 'panel_unknown', 'probe_unknown', 'needs_confirmation',
])

/** Reuse saved checks; normal stopped, untested and UDP panel-only states are not failures. */
export function deviceIssues(device: DeviceStatus): string[] {
  const reasons: string[] = []
  if (device.login_status === 'abnormal') {
    reasons.push(`登录异常：${device.login_message || 'SSH 登录测试失败'}`)
  }
  if (abnormalMonitorStatuses.has(device.monitor_status || '')) {
    const label = monitorStatusMeta[device.monitor_status!]?.label || '监控异常'
    reasons.push(`${label}：${device.monitor_message || '请打开详情查看最近的检测结果'}`)
  }
  return reasons
}
