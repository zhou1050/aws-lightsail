import { monitorStatusMeta } from './status'

/**
 * 总览的「待处理事项」：把散在四个页面的信号收拢成一条条可直接处理的事。
 *
 * 这次会话里真实发生过的几件事——流量超限到自动关机才发现、节点面板在线但客户端
 * 连不上、模板被改成开机校验不通过——都不是从总览看出来的，而是事后翻出来的。
 * 判定规则写成纯函数，便于单独测试，也避免和页面渲染纠缠在一起。
 */

export type AttentionSeverity = 'error' | 'warning'

export interface AttentionItem {
  key: string
  severity: AttentionSeverity
  title: string
  detail: string
  to: string
}

/** 这些监控状态说明节点当前不可用，必须处理。 */
const MONITOR_ERROR_STATUSES = new Set(['blocked', 'service_down', 'panel_down', 'error'])
/** 这些说明有疑点但还没坐实，提醒即可。panel_only 是 UDP 协议的正常状态，不算问题。 */
const MONITOR_WARNING_STATUSES = new Set([
  'suspect', 'signal_mismatch', 'panel_unknown', 'needs_confirmation', 'entry_cooldown',
])

/** 流量到这个比例就提醒，留出换机或调限额的时间，而不是等自动关机。 */
export const TRAFFIC_WARNING_RATIO = 0.8

interface InstanceLike {
  region: string
  name: string
  credential_id?: number | null
  monitor_status?: string | null
  monitor_message?: string | null
}

interface TrafficRowLike {
  region: string
  name: string
  credential_id?: number | null
  total_gb: number
  limit_gb: number | null
  over_limit: boolean
}

interface NodeLike {
  id: number
  name: string
  is_template?: boolean
  config_health?: { has_errors: boolean; issues: { severity: string; message: string }[] } | null
}

interface SniLike {
  id: number
  domain: string
  bound_node_id?: number | null
  qualification_status: string
}

export function instanceHref(instance: Pick<InstanceLike, 'region' | 'name' | 'credential_id'>): string {
  const credential = instance.credential_id ?? ''
  return `/instances/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}?credential_id=${credential}`
}

export function buildAttentionItems(input: {
  instances?: InstanceLike[]
  trafficRows?: TrafficRowLike[]
  nodes?: NodeLike[]
  sniEntries?: SniLike[]
  unresolvedConsistency?: number
}): AttentionItem[] {
  const items: AttentionItem[] = []

  for (const instance of input.instances || []) {
    const status = instance.monitor_status || ''
    const isError = MONITOR_ERROR_STATUSES.has(status)
    if (!isError && !MONITOR_WARNING_STATUSES.has(status)) continue
    items.push({
      key: `monitor:${instance.region}/${instance.name}`,
      severity: isError ? 'error' : 'warning',
      title: `${instance.name}（${instance.region}）${monitorStatusMeta[status]?.label || status}`,
      detail: instance.monitor_message || '打开实例详情查看探测与面板心跳',
      to: instanceHref(instance),
    })
  }

  for (const row of input.trafficRows || []) {
    const limit = row.limit_gb
    const ratio = limit && limit > 0 ? row.total_gb / limit : 0
    if (!row.over_limit && ratio < TRAFFIC_WARNING_RATIO) continue
    items.push({
      key: `traffic:${row.region}/${row.name}`,
      severity: row.over_limit ? 'error' : 'warning',
      title: `${row.name}（${row.region}）流量${row.over_limit ? '已超限' : '接近限额'}`,
      detail: `已用 ${row.total_gb} GB${limit ? ` / 限额 ${limit} GB（${Math.round(ratio * 100)}%）` : ''}`,
      to: instanceHref(row),
    })
  }

  for (const node of input.nodes || []) {
    const health = node.config_health
    if (!health?.has_errors) continue
    const errors = health.issues.filter((issue) => issue.severity === 'error')
    items.push({
      key: `node-health:${node.id}`,
      severity: 'error',
      title: `${node.is_template ? '模板' : '节点'} ${node.name}（#${node.id}）配置有 ${errors.length} 项错误`,
      // 坏模板会批量开出坏节点，所以模板的错误同样按 error 处理。
      detail: errors[0]?.message || '打开节点管理查看配置体检',
      to: '/nodes',
    })
  }

  const unresolved = input.unresolvedConsistency || 0
  if (unresolved > 0) {
    items.push({
      key: 'consistency',
      severity: 'warning',
      title: `配置一致性有 ${unresolved} 项未处理`,
      detail: '面板地址、实例 IP、DNS 记录或绑定关系对不上；确认无误可标记为符合预期',
      to: '/consistency',
    })
  }

  for (const entry of input.sniEntries || []) {
    if (!entry.bound_node_id || entry.qualification_status === 'qualified') continue
    items.push({
      key: `sni:${entry.id}`,
      severity: 'warning',
      title: `SNI ${entry.domain} 已绑定节点但当前不合格`,
      detail: '复检未通过或大陆可达性未验证，伪装目标可能已经失效',
      to: '/sni',
    })
  }

  // 错误排在提醒前面，同级保持各来源的原有顺序。
  return [
    ...items.filter((item) => item.severity === 'error'),
    ...items.filter((item) => item.severity === 'warning'),
  ]
}
