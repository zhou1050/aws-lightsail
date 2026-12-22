import { useEffect, useState } from 'react'
import { Alert, Button, Input, Select, Space, Table, Tag } from 'antd'
import { Link } from 'react-router-dom'
import api, { getErrorMessage, type Instance } from '../api/client'

const labels: Record<string, string> = {
  ssh: 'SSH', service: '运行服务', certificate: '证书', disk: '磁盘', memory: '内存',
  program_inventory: '程序档案', panel: '面板上报', log_auth: '认证日志', log_limit: '限流日志',
  log_tls: 'TLS 日志', log_other: '其他日志', log_oom: 'OOM 日志', log_clock: '时钟偏差日志',
}
const states: Record<string, string> = {
  confirmed: '确认异常', suspected: '疑似异常', unknown: '未知', stale: '过期', healthy: '正常',
  unconfigured: '未配置', not_applicable: '不适用',
}
type Check = { state: string; source: string; count?: number }
type Asset = { id: number; name: string; source: string; region: string; credential_id?: number; profile_id?: number
  node?: [string, number]; paths: { id: number; line: string; path: string }[]
  maintenance_until?: string; checks: Record<string, Check> }
type Incident = { id: number; asset_id: number; category: string; evidence: Check; opened_at: string
  last_seen_at: string; resolved_at?: string; muted: boolean; recovery_muted?: boolean }
type Overview = { assets: Asset[]; incidents: Incident[]; enabled: boolean }
const time = (value?: string) => value ? new Date(value).toLocaleString() : '—'
const advice: Record<string, string> = {
  ssh: '核对实例状态、SSH 指纹和认证结果', service: '查看服务状态与最近日志',
  certificate: '检查到期时间和续期任务', disk: '检查磁盘占用与日志保留',
  memory: '检查高内存进程与 OOM 日志', panel: '核对节点映射与最近上报',
  log_auth: '检查认证与访问权限', log_limit: '核对限流及额度', log_tls: '核对 TLS 证书和握手',
  log_oom: '检查系统内存和进程退出记录', log_clock: '检查时钟同步',
}
const issue = (check: Check) => ['confirmed', 'suspected'].includes(check.state)

export default function HealthCenter() {
  const [data, setData] = useState<Overview>({ assets: [], incidents: [], enabled: true })
  const [cloud, setCloud] = useState<Instance[]>([])
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function load() {
    setData((await api.get<Overview>('/health-center')).data)
  }
  useEffect(() => {
    void load().catch(error => setError(getErrorMessage(error)))
    void api.get<Instance[]>('/instances').then(r => setCloud(r.data)).catch(() => {})
  }, [])
  async function change(action: () => Promise<unknown>) {
    setBusy(true)
    setError('')
    try { await action(); await load() }
    catch (error) { setError(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  const key = (id: number | null | undefined, region: string, name: string) => JSON.stringify([id, region, name])
  const cloudIndex = new Map(cloud.map(a => [key(a.credential_id, a.region, a.name), a.state]))
  const matching = data.assets.filter(asset => asset.name.toLowerCase().includes(query.toLowerCase()) &&
      (filter === 'all' || Object.values(asset.checks).some(issue)))
    .sort((a, b) => Number(Object.values(b.checks).some(issue)) - Number(Object.values(a.checks).some(issue)))
  const names = new Map(data.assets.map(asset => [asset.id, asset.name]))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>健康与故障中心</h2>
    {error && <Alert type="warning" message={error} />}
    <Space wrap>
      <Input.Search allowClear placeholder="搜索资产" onChange={e => setQuery(e.target.value)} />
      <Select value={filter} onChange={setFilter} options={[{ value: 'all', label: '全部' }, { value: 'issues', label: '仅异常' }]} />
      <Button onClick={() => void change(async () => {})} loading={busy}>刷新</Button>
      <Button type="primary" disabled={!data.enabled} loading={busy}
        onClick={() => void change(() => api.post('/health-center/evaluate'))}>评估现有观测</Button>
    </Space>
    <Table size="small" rowKey="id" scroll={{ x: 780 }} dataSource={matching} expandable={{
      expandedRowRender: asset => <Space direction="vertical">
        <Space wrap>{Object.entries(asset.checks).map(([category, check]) =>
          <Tag key={category}>{labels[category]} · {states[check.state]}{check.count != null ? ' · ' + check.count : ''}</Tag>)}</Space>
        <Space wrap>
          {asset.node && <Link to="/panel-inventory">{asset.node[0]} #{asset.node[1]}</Link>}
          {asset.profile_id && <Link to="/servers">巡检详情与日志</Link>}
          {asset.paths.map(path => <Link key={path.id} to={'/komari?path=' + path.id}>{path.line} / {path.path}</Link>)}
        </Space>
      </Space>,
    }} columns={[
      { title: '资产', dataIndex: 'name' },
      { title: '云状态', render: (_, a) => a.source === 'aws' ? cloudIndex.get(key(a.credential_id, a.region, a.name)) || '未知' : '不适用' },
      { title: '异常证据', render: (_, a) => Object.entries(a.checks).filter(([, c]) => issue(c))
        .map(([category, check]) => <Tag color={check.state === 'confirmed' ? 'red' : 'orange'} key={category}>{labels[category]}</Tag>) },
      { title: '维护至', render: (_, a) => a.maintenance_until && Date.parse(a.maintenance_until) > Date.now() ? time(a.maintenance_until) : '—' },
      { title: '操作', render: (_, a) => {
        const active = !!a.maintenance_until && Date.parse(a.maintenance_until) > Date.now()
        return <Button size="small" disabled={busy} onClick={() => void change(() => api.put('/health-center/' + a.id + '/maintenance',
          { minutes: active ? 0 : 60 }))}>{active ? '结束维护' : '维护 1 小时'}</Button>
      } },
    ]} />
    <h3>故障记录</h3>
    <Table size="small" rowKey="id" scroll={{ x: 850 }} dataSource={data.incidents} columns={[
      { title: '资产', render: (_, i) => names.get(i.asset_id) || '#' + i.asset_id },
      { title: '类别 / 状态', render: (_, i) => labels[i.category] + ' · ' + (i.resolved_at ? '已恢复' : states[i.evidence.state]) },
      { title: '证据', render: (_, i) => i.evidence.source + (i.evidence.count != null ? ' · ' + i.evidence.count : '') },
      { title: '排查建议', render: (_, i) => advice[i.category] || '查看巡检详情' },
      { title: '首次发现', render: (_, i) => time(i.opened_at) },
      { title: '最近发现', render: (_, i) => time(i.last_seen_at) },
      { title: '恢复时间', render: (_, i) => time(i.resolved_at) },
      { title: '维护记录', render: (_, i) => [i.muted ? '维护期间发现' : '', i.recovery_muted ? '维护期间恢复' : ''].filter(Boolean).join(' · ') || '—' },
    ]} />
  </Space>
}
