import axios, { AxiosError } from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

api.interceptors.response.use(
  (res) => res,
  (error: AxiosError<{ detail?: string | { msg: string; loc?: Array<string | number> }[] }>) => {
    if (error.response?.status === 401) {
      const path = window.location.pathname
      if (path !== '/login') {
        localStorage.removeItem('token')
        localStorage.removeItem('user')
        window.location.href = '/login'
      }
    }
    return Promise.reject(error)
  },
)

export function getErrorMessage(err: unknown, fallback = '请求失败'): string {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) return detail.map((d) => {
      const path = (d.loc || []).map(String).filter((part) => !['body', 'query'].includes(part)).join('.')
      return path ? `${path}: ${d.msg}` : d.msg
    }).join('; ')
    return err.message || fallback
  }
  if (err instanceof Error) return err.message
  return fallback
}

export interface User {
  id: number
  username: string
  is_admin: boolean
  monthly_limit_gb: number | null
  auto_stop_on_limit_default?: boolean
  created_at: string
  has_credentials: boolean
  credential_count?: number
}

export interface CredentialItem {
  id: number
  access_key_masked: string
  account_label?: string | null
  is_default: boolean
  last_validated_at?: string | null
  created_at?: string | null
  /** Lightsail 每 Region 最大 vCPU，如 20 */
  vcpu_quota?: number | null
  /** 社区档位标签：5V / 8V / 32V */
  vcpu_tier?: string | null
  static_ip_quota?: number | null
  used_vcpu?: number | null
  used_instance_count?: number | null
  remaining_vcpu?: number | null
  quota_region?: string | null
  quota_message?: string | null
  quota_checked_at?: string | null
}

export interface CredentialOut {
  has_credentials: boolean
  items: CredentialItem[]
  id?: number | null
  access_key_masked?: string | null
  account_label?: string | null
  last_validated_at?: string | null
}

export interface InstanceTraffic {
  in_gb: number
  out_gb: number
  total_gb: number
  limit_gb: number | null
  over_limit: boolean
  year_month?: string | null
  last_synced_at?: string | null
  source?: string
}

export interface Instance {
  name: string
  region: string
  availability_zone?: string | null
  state: string
  public_ip?: string | null
  private_ip?: string | null
  blueprint_id?: string | null
  blueprint_name?: string | null
  bundle_id?: string | null
  is_static_ip: boolean
  static_ip_name?: string | null
  created_at?: string | null
  traffic?: InstanceTraffic | null
  monthly_limit_gb?: number | null
  auto_stop_on_limit?: boolean
  note?: string | null
  credential_id?: number | null
  account_label?: string | null
  root_password_saved?: boolean
  monitor_enabled?: boolean
  monitor_port?: number
  monitor_failure_threshold?: number
  monitor_cooldown_minutes?: number
  entry_failover_cooldown_minutes?: number
  entry_failover_max_changes_per_day?: number
  entry_last_failover_at?: string | null
  auto_change_ip?: boolean
  monitor_status?: string
  monitor_failures?: number
  monitor_last_checked_at?: string | null
  monitor_last_change_at?: string | null
  monitor_message?: string | null
  xiaov2board_node_id?: number | null
  xiaov2board_node_type?: string | null
  active_entry_id?: number | null
  active_entry?: EntryPoint | null
}

export interface EntryPoint {
  id: number
  name: string
  host: string
  service_port: number
  probe_port?: number | null
  management_mode: 'direct' | 'dns'
  dnsmgr_domain_id?: number | null
  dnsmgr_record_id?: string | null
  transport: 'tcp' | 'udp'
  note?: string | null
  status: 'unknown' | 'healthy' | 'unhealthy' | string
  last_probe_at?: string | null
  created_at: string
}

export interface EntryProbeLog {
  id: number
  entry_id?: number | null
  entry_name?: string | null
  event: string
  level: string
  summary: string
  created_at: string
}

export interface OperationLog {
  id: number
  user_id: number
  action: string
  region?: string | null
  target?: string | null
  status: string
  message?: string | null
  created_at: string
}

export interface OperationLogList {
  items: OperationLog[]
  total: number
  limit: number
  offset: number
}

export interface ConsistencyIssue {
  id: number
  user_id: number
  issue_type: string
  region?: string | null
  instance_name?: string | null
  node_type?: string | null
  node_id?: number | null
  entry_id?: number | null
  object_label: string
  expected_value: string
  actual_value: string
  first_detected_at: string
  last_confirmed_at: string
  is_expected: boolean
  expected_note?: string | null
  expected_at?: string | null
}

export interface ConsistencyIssueList {
  items: ConsistencyIssue[]
  total: number
  unresolved_count: number
  orphan_exclude_tags: string[]
}

export type V2NodeProtocol =
  | 'shadowsocks'
  | 'vmess'
  | 'vless'
  | 'trojan'
  | 'tuic'
  | 'hysteria2'
  | 'anytls'

export type V2NodeNetwork = 'tcp' | 'ws' | 'grpc' | 'http' | 'httpupgrade' | 'xhttp'

export type NodeFormMode = 'node' | 'template'
export type NodeFormSection = 'basic' | 'security' | 'transport' | 'protocol' | 'advanced'
export type NodeFieldState = 'required' | 'optional' | 'fixed'

export interface NodeFormFieldDefinition {
  section: NodeFormSection
  state: NodeFieldState
  template_state?: NodeFieldState
  default?: unknown
  value?: unknown
  options?: Array<string | number>
  requires?: string
  when?: Record<string, unknown>
  json_field?: 'tls_settings' | 'network_settings'
  json_path?: string[]
  must_include?: string
}

export interface NodeProtocolCapability {
  tls_modes: number[]
  networks: V2NodeNetwork[]
  required: string[]
  special: string[]
  protocol_fields: Record<string, NodeFormFieldDefinition>
  fixed_listen_ip?: string | null
  json_fields: Array<'tls_settings' | 'network_settings' | 'encryption_settings' | 'padding_scheme'>
  reality_sni_library: boolean
  allows_port_range: boolean
  submit_defaults: Record<string, unknown>
}

export interface NodeFormCapabilityCatalog {
  version: number
  default_protocol: V2NodeProtocol
  sections: Array<{ key: NodeFormSection; label: string }>
  common_fields: Record<string, NodeFormFieldDefinition>
  security_rules: Record<string, {
    fields: Record<string, NodeFormFieldDefinition>
    variants?: Record<string, Record<string, NodeFormFieldDefinition>>
  }>
  transport_rules: Record<string, Record<string, NodeFormFieldDefinition>>
  compatibility_defaults: Record<string, unknown>
  submit_contract: { fields: string[]; binary_fields: string[] }
  nested_validation_sections: Record<string, NodeFormSection>
  protocols: Record<V2NodeProtocol, NodeProtocolCapability>
}

export interface V2NodeConfigIssue {
  code: string
  field: string
  severity: 'error' | 'warning'
  message: string
  fix: string
}

export interface V2NodeConfigHealth {
  ok: boolean
  has_errors: boolean
  status: 'healthy' | 'warning' | 'error'
  issues: V2NodeConfigIssue[]
}

export interface V2Node {
  id: number
  type: 'v2node'
  name: string
  host: string
  port: number | string
  server_port: number
  group_id: number[]
  protocol: V2NodeProtocol
  tls: 0 | 1 | 2
  network?: V2NodeNetwork | null
  disable_sni: 0 | 1
  zero_rtt_handshake: 0 | 1
  rate: number
  route_id?: number | null
  parent_id?: number | null
  listen_ip?: string | null
  tls_settings?: Record<string, unknown> | null
  flow?: string | null
  network_settings?: Record<string, unknown> | null
  trusted_x_forwarded_for?: string[] | null
  encryption?: string | null
  encryption_settings?: Record<string, unknown> | null
  udp_relay_mode?: string | null
  congestion_control?: string | null
  cipher?: string | null
  up_mbps?: number | null
  down_mbps?: number | null
  obfs?: string | null
  obfs_password?: string | null
  padding_scheme?: unknown
  tags?: string[] | null
  show?: 0 | 1
  sort?: number | null
  available_status?: number | null
  last_check_at?: number | string | null
  enabled?: boolean
  config_health?: V2NodeConfigHealth | null
  is_template?: boolean
  template_requirements?: {
    cert_mode?: string | null
    needs_domain: boolean
    needs_reality_sni: boolean
    has_fixed_reality_sni: boolean
  } | null
}

export interface V2NodeBatchDeleteResult {
  message: string
  succeeded: number[]
  failed: { id: number; error: string }[]
}

export interface DnsmgrDomain {
  id: number
  name: string
  typename?: string
}

export interface DnsmgrRecord {
  RecordId: string | number
  Name: string
  Type: string
  Value: string | string[]
  LineName?: string
}

export interface SniEntry {
  id: number
  user_id: number
  domain: string
  note?: string | null
  tls13_ok: boolean | null
  http2_ok: boolean | null
  is_redirect: boolean | null
  ocsp_stapling: boolean | null
  reachable_from_host: boolean | null
  chain_valid: boolean | null
  chain_issue?: string | null
  latency_ms?: number | null
  cert_expires_at?: string | null
  last_checked_at?: string | null
  check_error?: string | null
  cn_reachable: boolean | null
  cn_marked_at?: string | null
  bound_node_id?: number | null
  bound_node_type?: string | null
  automatic_ok: boolean | null
  qualified: boolean
  qualification_status: 'unverified' | 'cn_unverified' | 'qualified' | 'unqualified'
}

export interface SniBatchResult {
  domain?: string | null
  id?: number | null
  status: 'added' | 'skipped' | 'invalid' | 'deleted' | 'failed'
  reason: string
}

export interface ExternalNode {
  id: number
  name: string
  region: string
  external_host: string
  note?: string | null
  monitor_enabled: boolean
  monitor_port: number
  monitor_failure_threshold: number
  monitor_status: string
  monitor_failures: number
  monitor_last_checked_at?: string | null
  monitor_message?: string | null
  xiaov2board_node_id?: number | null
  xiaov2board_node_type?: string | null
  active_entry_id?: number | null
  auto_change_ip: false
  traffic_applicable: false
  created_at: string
}

export interface TrafficSummary {
  year_month: string
  instances: {
    region: string
    name: string
    credential_id?: number | null
    account_label?: string | null
    in_gb: number
    out_gb: number
    total_gb: number
    limit_gb: number | null
    over_limit: boolean
    auto_stop_on_limit?: boolean
    year_month: string
    last_synced_at?: string | null
    source?: string
  }[]
  by_region: {
    region: string
    total_gb: number
    instance_count: number
  }[]
  note: string
}

export default api
