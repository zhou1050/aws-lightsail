import { clearPageCache } from '../utils/pageCache'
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
        clearPageCache()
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
      const path = (d.loc || []).map(String).filter((part: string) => !['body', 'query'].includes(part)).join('.')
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
  monthly_transfer_gb?: number | null
  cpu_count?: number | null
  ram_size_gb?: number | null
  disks?: { name?: string; size_gb?: number; is_system?: boolean }[]
  firewall_all_open?: boolean
  firewall_checked_at?: string
  firewall_error?: string
  name: string
  region: string
  availability_zone?: string | null
  state: string
  public_ip?: string | null
  last_known_public_ip?: string | null
  last_known_ip_seen_at?: string | null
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
  login_status?: string
  login_message?: string | null
  login_checked_at?: string | null
  login_checked_ip?: string | null
  root_password_saved?: boolean
  monitor_enabled?: boolean
  monitor_port?: number
  monitor_failure_threshold?: number
  monitor_cooldown_minutes?: number
  auto_change_ip?: boolean
  monitor_status?: string
  monitor_failures?: number
  monitor_last_checked_at?: string | null
  monitor_last_change_at?: string | null
  monitor_message?: string | null
  xiaov2board_node_id?: number | null
  xiaov2board_node_type?: string | null
  startup_script?: string | null
  startup_script_mode?: string | null
  startup_script_pending?: boolean
  startup_variables?: Record<string, string> | null
  startup_script_source?: 'instance' | 'default' | null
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

/** 只读：节点参数本身在 Xiaov2board 面板上维护，这里只用于展示和绑定。 */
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
  bound_instance?: { region: string; name: string } | null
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

export interface StartupTemplate {
  script: string | null
  mode: string
  variables: Record<string, string>
  builtin_variables: Record<string, string>
  recommended_template: string
  examples: { name: string; note: string; text: string }[]
  updated_at?: string | null
}

export interface IpChangePlan {
  bound: boolean
  node_id?: number | null
  host?: string | null
  mode?: 'panel' | 'dns' | null
  ok: boolean
  message: string
}
