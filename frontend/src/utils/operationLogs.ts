export type OperationMeta = { label: string; color: string }

export const operationActionMeta: Record<string, OperationMeta> = {
  batch_update_traffic_limits: { label: '批量设置流量门限', color: 'blue' },
  open_instance_ports: { label: '开放全部端口', color: 'orange' },
  test_instance_login: { label: '测试 SSH 登录', color: 'cyan' },
  verify_instance_password: { label: '复测登录密码', color: 'geekblue' },
  update_instance_password: { label: '修改登录密码', color: 'purple' },
  enable_region: { label: '启用 AWS 区域', color: 'blue' },
  upgrade_account_plan: { label: '升级付费计划', color: 'purple' },
  create_organization_account: { label: '创建组织子账户', color: 'purple' },
  create_instance: { label: '创建实例', color: 'blue' },
  delete_instance: { label: '删除实例', color: 'red' },
  change_ip: { label: '手动换 IP', color: 'orange' },
  auto_change_ip: { label: '自动换 IP', color: 'orange' },
  reset_system: { label: '重置系统', color: 'volcano' },
  replace_instance: { label: '换机', color: 'purple' },
  takeover_node_binding: { label: '接管节点', color: 'purple' },
  auto_stop_on_limit: { label: '超限自动关机', color: 'red' },
  auto_stop: { label: '超限自动关机', color: 'red' },
  entry_failover: { label: '入口秒切', color: 'gold' },
  monitor_status_change: { label: '监控状态变化', color: 'cyan' },
  start: { label: '开机', color: 'green' },
  stop: { label: '关机', color: 'orange' },
  reboot: { label: '重启', color: 'blue' },
  ssh_terminal: { label: 'SSH 终端登录', color: 'cyan' },
  exec_command: { label: '远程命令', color: 'magenta' },
  view_instance_password: { label: '查看登录密码', color: 'geekblue' },
  add_credentials: { label: '新增 AWS 凭证', color: 'blue' },
  delete_credentials: { label: '删除 AWS 凭证', color: 'red' },
  interactive_exec: { label: '交互执行命令', color: 'blue' },
  reply_quota_case: { label: '回复配额工单', color: 'blue' },
  close_quota_case: { label: '关闭配额支持工单', color: 'orange' },
  request_quota_increase: { label: '提交配额申请', color: 'blue' },
  refresh_quotas: { label: '刷新配额', color: 'green' },
  save_dnsmgr_config: { label: '保存 DNS 配置', color: 'blue' },
  save_notification_config: { label: '保存通知配置', color: 'blue' },
}

export const operationStatusMeta: Record<string, OperationMeta> = {
  success: { label: '成功', color: 'green' },
  error: { label: '失败', color: 'red' },
  healthy: { label: '正常', color: 'green' },
  blocked: { label: '连接失败', color: 'red' },
  suspect: { label: '疑似异常', color: 'orange' },
  signal_mismatch: { label: '疑似封锁', color: 'orange' },
  service_down: { label: '服务故障', color: 'red' },
  panel_down: { label: '节点心跳离线', color: 'red' },
  panel_unknown: { label: '面板状态未知', color: 'orange' },
  needs_confirmation: { label: '待确认', color: 'orange' },
  cooldown: { label: '冷却中', color: 'blue' },
  entry_cooldown: { label: '入口冷却', color: 'orange' },
  paused: { label: '已暂停', color: 'default' },
  busy: { label: '操作中', color: 'processing' },
  dns_propagating: { label: 'DNS 生效中', color: 'processing' },
}

export const operationActionOptions = Object.entries(operationActionMeta).map(
  ([value, meta]) => ({ value, label: meta.label }),
)

export function actionMeta(action: string): OperationMeta {
  return operationActionMeta[action] || { label: action, color: 'default' }
}

export function statusMeta(status: string): OperationMeta {
  return operationStatusMeta[status] || { label: status, color: 'default' }
}
