import { useEffect, useState } from 'react'
import { Alert, Button, Input, Select, Space, Table, Tag } from 'antd'
import api, { getErrorMessage } from '../api/client'

const protocolColors: Record<string, string> = {
  vless: 'blue', hysteria2: 'cyan', anytls: 'purple', trojan: 'magenta',
  shadowsocks: 'geekblue', vmess: 'volcano', tuic: 'green', hysteria: 'gold',
}

type Node = {
  protocol?: string; type: string; id: number; name?: string; host?: string; tags?: string[]; groups?: number[]
  last_check_at?: string; available_status?: number; traffic_bytes?: number
  legacy_settings: number[]; local_assets: { asset_id: number; name: string }[]
  candidates?: number[]; conflict?: boolean
}
type Snapshot = { synced_at?: string; nodes: Node[]; unconfirmed: Node[]; panel_changed?: boolean }

export default function PanelInventoryPage() {
  const [snapshot, setSnapshot] = useState<Snapshot>({ nodes: [], unconfirmed: [] })
  const [warning, setWarning] = useState('')
  const [busy, setBusy] = useState(false)
  const [group, setGroup] = useState<number>()
  const [protocol, setProtocol] = useState<string>()
  const [search, setSearch] = useState('')
  async function load() {
    setSnapshot((await api.get<Snapshot>('/panel-inventory')).data)
  }
  useEffect(() => { void load().catch(error => setWarning(getErrorMessage(error))) }, [])
  async function sync() {
    setBusy(true)
    setWarning('')
    try { await api.post('/panel-inventory/sync'); await load() }
    catch (error) { setWarning(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  const query = search.trim().toLowerCase()
  const protocols = [...new Set(snapshot.nodes.map(node => node.protocol).filter((value): value is string => !!value))].sort()
  const matrix = new Map<number, Record<string, number>>()
  for (const node of snapshot.nodes) {
    if (!node.protocol) continue
    for (const id of new Set(node.groups ?? [])) {
      const counts = matrix.get(id) ?? Object.create(null) as Record<string, number>
      counts[node.protocol] = (counts[node.protocol] ?? 0) + 1
      matrix.set(id, counts)
    }
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>面板节点档案</h2>
    {warning && <Alert type="warning" message={warning} />}
    {snapshot.panel_changed && <Alert type="warning" message="面板配置已变化，请重新同步" />}
    <Space wrap>
      <Button type="primary" loading={busy} onClick={() => void sync()}>读取面板并保存快照</Button>
      <Input.Search allowClear placeholder="搜索名称、类型或地址" onChange={event => setSearch(event.target.value)} />
      <Select allowClear placeholder="协议筛选" style={{ width: 132 }} value={protocol} onChange={setProtocol}
        options={protocols.map(value => ({ value, label: value }))} />
      <Select allowClear placeholder="权限组核对" style={{ width: 160 }} value={group} onChange={setGroup}
        options={[...new Set(snapshot.nodes.flatMap(n => n.groups || []))].sort((a,b) => a-b).map(value => ({ value, label: '#' + value }))} />
      <span>快照时间 {snapshot.synced_at ? new Date(snapshot.synced_at).toLocaleString() : '—'}</span>
    </Space>
    <Table size="small" scroll={{ x: 1000 }} rowKey={node => node.type + ':' + node.id}
      dataSource={snapshot.nodes.filter(node => (!protocol || node.protocol === protocol) && (group == null || node.groups?.includes(group)) && [node.name, node.protocol, node.type, node.host, String(node.id)]
        .some(value => value?.toLowerCase().includes(query)))} columns={[
        { title: '节点', render: (_, n) => <>{n.name || '未命名'} <Tag>{n.type} #{n.id}</Tag></> },
        { title: '协议档案', render: (_, n) => n.protocol ? <Tag color={protocolColors[n.protocol]}>{n.protocol}</Tag> : '—' },
        { title: '地址', dataIndex: 'host' },
        { title: '标签 / 权限组', render: (_, n) => [n.tags?.join('、'), n.groups?.join('、')].filter(Boolean).join(' / ') || '—' },
        { title: '上报 / 状态码', render: (_, n) => [n.last_check_at, n.available_status].filter(v => v != null).join(' / ') || '—' },
        { title: '累计流量', render: (_, n) => n.traffic_bytes == null ? '—' : (n.traffic_bytes / 1024 ** 3).toFixed(2) + ' GiB' },
        { title: '本地关联', render: (_, n) => <Space wrap>
          {n.conflict && <Tag color="error">绑定冲突</Tag>}
          {n.legacy_settings.map(id => <Tag key={'setting-' + id}>旧设置 #{id}</Tag>)}
          {n.local_assets.map(a => <Tag key={a.asset_id}>{a.name} #{a.asset_id}</Tag>)}
          {!n.legacy_settings.length && !n.local_assets.length && n.candidates?.map(id => <Tag key={id}>同名候选 #{id}</Tag>)}
        </Space> },
      ]} />
    {matrix.size > 0 && <details>
      <summary>权限组与协议矩阵（节点数）</summary>
      <Table size="small" rowKey="id" dataSource={[...matrix].sort(([a], [b]) => a - b).map(([id, counts]) => ({ id, counts }))}
        scroll={{ x: 600 }} columns={[
          { title: '权限组', render: (_, row) => <Button size="small" type="link" onClick={() => setGroup(row.id)}>#{row.id}</Button> },
          ...protocols.map(protocol => ({ title: protocol, key: protocol, render: (_: unknown, row: { counts: Record<string, number> }) => row.counts[protocol] ?? 0 })),
        ]} />
    </details>}
    {snapshot.unconfirmed.length > 0 && <Alert type="warning" message="本次快照未见的绑定"
      description={snapshot.unconfirmed.map(n => n.type + ' #' + n.id).join('、')} />}
  </Space>
}
