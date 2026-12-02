export type StatusMeta = { label: string; color: string }

export const monitorStatusMeta: Record<string, StatusMeta> = {
  disabled: { label: '未开启', color: 'default' },
  unknown: { label: '未检测', color: 'default' },
  healthy: { label: '正常', color: 'green' },
  panel_only: { label: '仅面板心跳', color: 'green' },
  dns_propagating: { label: 'DNS 生效中', color: 'processing' },
  suspect: { label: '疑似异常', color: 'orange' },
  signal_mismatch: { label: '疑似封锁', color: 'orange' },
  external_alert: { label: '外部节点告警', color: 'red' },
  blocked: { label: '连接失败', color: 'red' },
  service_down: { label: '服务故障', color: 'red' },
  panel_down: { label: '节点心跳离线', color: 'red' },
  panel_unknown: { label: '面板状态未知', color: 'orange' },
  probe_unknown: { label: 'DNS 解析未知', color: 'orange' },
  needs_confirmation: { label: '待确认', color: 'orange' },
  error: { label: '检测错误', color: 'red' },
  entry_cooldown: { label: '入口冷却', color: 'orange' },
  cooldown: { label: '冷却中', color: 'blue' },
  paused: { label: '已暂停', color: 'default' },
  busy: { label: '操作中', color: 'processing' },
}

export const entryStatusMeta: Record<string, StatusMeta> = {
  healthy: { label: '健康', color: 'green' },
  unhealthy: { label: '不可达', color: 'red' },
  unknown: { label: '未知', color: 'default' },
}

export const consistencyStatusMeta: Record<string, StatusMeta> = {
  unresolved: { label: '待处理', color: 'red' },
  expected: { label: '符合预期', color: 'green' },
}


export const loginStatusMeta: Record<string, { label: string; color: string }> = {
  unchecked: { label: '未测试', color: 'default' },
  healthy: { label: '登录正常', color: 'success' },
  abnormal: { label: '登录异常', color: 'error' },
  unavailable: { label: '未能测试', color: 'warning' },
  stale: { label: '待复测', color: 'warning' },
}
