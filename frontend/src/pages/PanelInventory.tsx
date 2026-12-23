import { useEffect, useState } from 'react'
import { Alert, Button, Input, Modal, Select, Space, Table, Tag } from 'antd'
import api, { getErrorMessage } from '../api/client'

const protocolColors: Record<string, string> = {
  vless: 'blue', hysteria2: 'cyan', anytls: 'purple', trojan: 'magenta',
  shadowsocks: 'geekblue', vmess: 'volcano', tuic: 'green', hysteria: 'gold',
}

const inspectionLabels: Record<string, string> = {
  healthy: '正常', stale: '过期', confirmed: '异常', suspected: '疑似异常',
  unknown: '未知', unconfigured: '未配置', not_applicable: '不适用',
}

const inspectionColors: Record<string, string> = {
  healthy: 'success', confirmed: 'error', suspected: 'warning', stale: 'warning',
}
const reportStates: Record<number, { color: string; label: string }> = {
  0: { color: 'error', label: '无近期拉取' },
  1: { color: 'warning', label: '待上报' },
  2: { color: 'success', label: '近期在线' },
}

function inspectionTag(label: string, state: string) {
  return <Tag color={inspectionColors[state]}>{label} {inspectionLabels[state] ?? state}</Tag>
}

type Node = {
  group_names?: Record<string, string> | null; parent_id?: number; parent_known?: boolean; children?: number[]
  visible?: boolean; port?: number | string; server_port?: number | string
  inspections?: { setting_id: number; checked_at?: string; ssh: string; service: string; certificate: string }[]
  protocol?: string; type: string; id: number; name?: string; host?: string; tags?: string[]; groups?: number[]
  last_check_at?: string; available_status?: number; traffic_bytes?: number
  legacy_settings: number[]; local_assets: { asset_id: number; name: string }[]
  candidates?: number[]; conflict?: boolean
}
type Snapshot = { synced_at?: string; nodes: Node[]; unconfirmed: Node[]; panel_changed?: boolean }

function formatCheckTime(value?: string) {
  if (!value || value === '0') return '—'
  const time = /^\d{10}$/.test(value) ? new Date(Number(value) * 1000) : new Date(value)
  return Number.isNaN(time.getTime()) ? '—' : time.toLocaleString()
}

export default function PanelInventoryPage() {
  const [snapshot, setSnapshot] = useState<Snapshot>({ nodes: [], unconfirmed: [] })
  const [warning, setWarning] = useState('')
  const [busy, setBusy] = useState(false)
  const [chosen, setChosen] = useState<React.Key[]>([])
  const [preview, setPreview] = useState(false)
  const [visibility, setVisibility] = useState<string>()
  const [nodeType, setNodeType] = useState<string>()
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
    try { await api.post('/panel-inventory/sync'); await load(); setChosen([]) }
    catch (error) { setWarning(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  const query = search.trim().toLowerCase()
  const protocols = [...new Set(snapshot.nodes.map(node => node.protocol).filter((value): value is string => !!value))].sort()
  const groupNames = Object.assign({}, ...snapshot.nodes.map(node => node.group_names ?? {})) as Record<string, string>
  const groupLabel = (id: number) => groupNames[id] || '未解析 #' + id
  const missingGroupNames = snapshot.nodes.some(node => node.groups?.some(id => !groupNames[id]))
  const scopedNodes = snapshot.nodes.filter(node => !nodeType || node.type === nodeType)
  const groups = [...new Set(scopedNodes.flatMap(node => node.groups ?? []))].sort((a, b) => a - b)
  const matrix = new Map<number, Record<string, number>>()
  for (const node of scopedNodes) {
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
    {missingGroupNames && <Alert type="warning" showIcon
      message={snapshot.nodes.some(node => node.groups?.length && node.group_names === undefined)
        ? '旧快照未保存权限组名称，请点击「读取面板并保存快照」更新'
        : '部分权限组名称未取得，请重新同步并核对 XiaoV2board 权限组列表'} />}
    <Space wrap>
      <Button type="primary" loading={busy} onClick={() => void sync()}>读取面板并保存快照</Button>
      <Input.Search allowClear placeholder="搜索名称、类型或地址" onChange={event => setSearch(event.target.value)} />
      <Select allowClear placeholder="协议筛选" style={{ width: 132 }} value={protocol} onChange={setProtocol}
        options={protocols.map(value => ({ value, label: value }))} />
      <Select allowClear placeholder="节点类型" style={{ width: 132 }} value={nodeType}
        onChange={value => { setNodeType(value); setGroup(undefined) }}
        options={[...new Set(snapshot.nodes.map(node => node.type))].sort().map(value => ({ value, label: value }))} />
      <Select allowClear placeholder="订阅显隐" style={{ width: 110 }} value={visibility} onChange={setVisibility}
        options={[{ value: 'shown', label: '可见' }, { value: 'hidden', label: '隐藏' }, { value: 'unknown', label: '未知' }]} />
      <Select allowClear showSearch optionFilterProp="label" placeholder="权限组筛选" style={{ width: 160 }} value={group} onChange={setGroup}
        options={groups.map(value => ({ value, label: groupLabel(value) }))} />
      <Button disabled={!chosen.length || busy} onClick={() => setPreview(true)}>历史节点删除预检（{chosen.length}）</Button>
      <span>快照时间 {snapshot.synced_at ? new Date(snapshot.synced_at).toLocaleString() : '—'}</span>
    </Space>
    <Modal title="历史节点删除预检 · 仅模拟" open={preview} footer={null} onCancel={() => setPreview(false)} width={780}>
      <Alert type="info" message="预检依据本地快照和绑定。外部服务端、历史客户端、路由和实时引用仍需核对。" />
      <Table size="small" rowKey={n => n.type + ':' + n.id}
        dataSource={snapshot.nodes.filter(n => chosen.includes(n.type + ':' + n.id))}
        columns={[
          { title: '节点', render: (_, n) => n.type + ' #' + n.id + ' ' + (n.name ?? '') },
          { title: '结果', render: (_, n) => {
            const snapshotAge = Date.now() - new Date(snapshot.synced_at ?? '').getTime()
            const reasons = [(!Number.isFinite(snapshotAge) || snapshotAge < 0 || snapshotAge > 20 * 60_000) && '快照过期或时间未知',
              snapshot.nodes.some(node => node.type === n.type && !node.parent_known) && '同类型存在关系未知的节点',
              n.visible !== false && (n.visible ? '订阅可见' : '显隐未知'),
              (!n.parent_known || !!n.parent_id || !!n.children?.length) && '存在父子关系或关系未知',
              (!!n.local_assets.length || !!n.legacy_settings.length || !!n.candidates?.length || n.conflict) && '有绑定、同名候选或冲突',
              n.groups == null && '权限组未知',
              !!n.groups?.length && '已分配权限组'].filter(Boolean)
            return reasons.length ? <Tag color="orange">{reasons.join(' · ')}</Tag> : <Tag>待核对外部引用</Tag>
          }},
        ]} />
    </Modal>
    <Table size="small" tableLayout="fixed" rowSelection={{ selectedRowKeys: chosen, onChange: setChosen }}
      scroll={{ x: 2065 }} rowKey={node => node.type + ':' + node.id}
      expandable={{ childrenColumnName: 'treeRows', expandedRowRender: n => {
        const inspections = n.inspections ?? []
        return <div style={{ overflowWrap: 'anywhere' }}>
          <div><strong>{n.name || '未命名'}</strong> · {n.type} #{n.id}</div>
          <div>地址 {n.host ?? '—'} · 订阅端口 {n.port ?? '—'} · 服务端端口 {n.server_port ?? '—'}</div>
          <div>权限组 {n.groups?.map(groupLabel).join('、') || (n.groups == null ? '未取得' : '无')} · 标签 {n.tags?.join('、') || '—'}</div>
          <div>父节点 {n.parent_id ? '#' + n.parent_id : n.parent_known ? '—' : '未知'} · 子节点 {n.children?.map(id => '#' + id).join('、') || '—'}</div>
          <div>本地关联 {[...n.legacy_settings.map(id => '旧设置 #' + id), ...n.local_assets.map(a => a.name + ' #' + a.asset_id),
            ...(n.candidates ?? []).map(id => '同名候选 #' + id), ...(n.conflict ? ['绑定冲突'] : [])].join('、') || '—'}</div>
          {!inspections.length && <div>资产巡检 —</div>}
          {inspections.map(i => <div key={i.setting_id}>#{i.setting_id} · {inspectionTag('SSH', i.ssh)}{inspectionTag('服务', i.service)}{inspectionTag('证书', i.certificate)}
            {i.checked_at && ' · ' + new Date(i.checked_at).toLocaleString()}</div>)}
        </div>
      } }}
      dataSource={scopedNodes.filter(node => (!visibility || visibility === (node.visible == null ? 'unknown' : node.visible ? 'shown' : 'hidden'))
        && (!protocol || node.protocol === protocol) && (group == null || node.groups?.includes(group)) && [node.name, node.protocol, node.type, node.host, String(node.id)]
        .some(value => value?.toLowerCase().includes(query)))} columns={[
        { title: '节点名称', width: 200, ellipsis: true, render: (_, n) => n.name || '未命名' },
        { title: '节点序号', width: 74, render: (_, n) => <strong>#{n.id}</strong> },
        { title: '父节点序号', width: 90, render: (_, n) => n.parent_id ? <Tag color="blue">#{n.parent_id}</Tag> : n.parent_known ? '—' : '未知' },
        { title: '节点类型', width: 92, dataIndex: 'type' },
        { title: '协议', width: 105, render: (_, n) => n.protocol ? <Tag color={protocolColors[n.protocol]}>{n.protocol}</Tag> : '—' },
        { title: '地址', width: 225, ellipsis: true, render: (_, n) => n.host ?? '—' },
        { title: '连接端口', width: 80, ellipsis: true, render: (_, n) => n.port ?? '—' },
        { title: '服务端口', width: 80, ellipsis: true, render: (_, n) => n.server_port ?? '—' },
        { title: '显隐', width: 65, render: (_, n) => <Tag color={n.visible ? 'success' : undefined}>{n.visible == null ? '未知' : n.visible ? '可见' : '隐藏'}</Tag> },
        { title: '子节点数', width: 75, render: (_, n) => n.children?.length ? <Tag color="blue">{n.children.length}</Tag> : n.children?.length ?? '—' },
        { title: '权限组', width: 270, render: (_, n) => n.groups?.length
          ? <Space size={[4, 2]} wrap>{[...new Set(n.groups)].map(id =>
            <Tag key={id} color={groupNames[id] ? 'blue' : 'warning'} style={{ margin: 0, whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{groupLabel(id)}</Tag>)}</Space>
          : n.groups == null ? '未取得' : '无' },
        { title: '标签', width: 95, ellipsis: true, render: (_, n) => n.tags?.join('、') || '—' },
        { title: '上报时间', width: 145, ellipsis: true, render: (_, n) => formatCheckTime(n.last_check_at) },
        { title: '在线状态', width: 120, render: (_, n) => {
          const code = n.available_status
          const state = code == null ? undefined : reportStates[code]
          return <Tag color={state?.color}>
            {state?.label ?? '未知'}
          </Tag>
        } },
        { title: '累计流量', width: 85, render: (_, n) => n.traffic_bytes == null ? '—' : (n.traffic_bytes / 1024 ** 3).toFixed(2) + ' GiB' },
        { title: '本地关联', width: 90, render: (_, n) => n.conflict ? <Tag color="error">绑定冲突</Tag>
          : n.local_assets.length || n.legacy_settings.length ? <Tag color="success">已关联</Tag> : n.candidates?.length ? <Tag color="warning">同名候选</Tag> : '—' },
        { title: '资产巡检', width: 100, render: (_, n) => {
          if (!n.inspections?.length) return '—'
          const states = n.inspections.flatMap(i => [i.ssh, i.service, i.certificate])
          if (states.includes('confirmed')) return <Tag color="error">有异常</Tag>
          if (states.includes('suspected')) return <Tag color="warning">疑似异常</Tag>
          if (states.includes('stale')) return <Tag color="warning">数据过期</Tag>
          if (states.some(state => state !== 'healthy' && state !== 'not_applicable')) return <Tag>未判定</Tag>
          return <Tag color="success">正常</Tag>
        } },
      ]} />
    {matrix.size > 0 && <details>
      <summary>权限组与协议矩阵（节点数）</summary>
      <Table size="small" rowKey="id" dataSource={[...matrix].sort(([a], [b]) => a - b).map(([id, counts]) => ({ id, counts }))}
        scroll={{ x: 600 }} columns={[
          { title: '权限组', render: (_, row) => <Button size="small" type="link" onClick={() => setGroup(row.id)}>{groupLabel(row.id)}</Button> },
          ...protocols.map(protocol => ({ title: protocol, key: protocol, render: (_: unknown, row: { counts: Record<string, number> }) => row.counts[protocol] ?? 0 })),
        ]} />
    </details>}
    {snapshot.unconfirmed.length > 0 && <Alert type="warning" message="本次快照未见的绑定"
      description={snapshot.unconfirmed.map(n => n.type + ' #' + n.id).join('、')} />}
  </Space>
}
