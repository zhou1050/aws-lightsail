import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Table, Tag, message } from 'antd'
import type { TableColumnsType } from 'antd'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import api, { getErrorMessage, type Instance } from '../api/client'
import { clampWidth, parseWidths } from '../utils/columnWidths'

const roleNames = { entry: '入口机', relay: '中转机', exit: '落地机' }
type Role = keyof typeof roleNames
type Details = { provider: string; country: string; expires_on?: string; monthly_cost?: number | string; currency: string; reset_day?: number; allowance_gb?: number; tags: string[]; roles: Role[] }
type Asset = { ctyun?: { instance_id: string; status?: string; flavor?: string }; asset_id: number; credential_id?: number; legacy_present: boolean; source: string; name: string; region: string; address?: string; last_ip?: string; ssh_enrolled: boolean; ssh_status?: string; address_history: { address: string; observed_at: string }[]; details: Details; roles: Role[]; bindings: [string, string, number][]; legacy_node?: [string, number] }
type Path = { line_name: string; path_key: string; revision: number; active: boolean; asset_ids: number[] }
type Draft = Pick<Path, 'line_name' | 'path_key' | 'asset_ids'> & { expected_revision: number }
type Inventory = { assets: Asset[]; paths: Path[] }
type Row = { key: string; asset?: Asset; cloud?: Instance; name: string; region: string; source: string }
const widthsKey = 'nodekeeper.asset.column-widths'
const instanceKey = (id: number | null | undefined, region: string, name: string) => JSON.stringify([id, region, name])

export default function AssetsPage({unified=false}:{unified?:boolean}) {
  const navigate = useNavigate()
  const location = useLocation()
  useEffect(() => {
    if (Array.isArray(location.state?.ctyunRecords)) {
      setCtyunText(JSON.stringify(location.state.ctyunRecords, null, 2))
      setCtyunPreview(undefined)
      setCtyunOpen(true)
      navigate('/assets', { replace: true, state: null })
    }
  }, [location.state, navigate])
  const [ctyunOpen, setCtyunOpen] = useState(false)
  const [ctyunText, setCtyunText] = useState('')
  const [ctyunPreview, setCtyunPreview] = useState<{ instance_id: string; action: string }[]>()
  const [ctyunBusy, setCtyunBusy] = useState(false)
  async function importCtyun(apply: boolean) {
    setCtyunBusy(true)
    try {
      const records: unknown = JSON.parse(ctyunText)
      if (!Array.isArray(records)) throw new Error('请输入 JSON 数组')
      const { data } = await api.post<{ instance_id: string; action: string }[]>('/assets/ctyun/import', { records, apply })
      setCtyunPreview(apply ? data.map(row => row.action === 'create' ? { ...row, action: 'created' } : row) : data)
      if (apply) { message.success('导入处理完成'); await reload() }
    } catch (error) { message.error(getErrorMessage(error)) }
    finally { setCtyunBusy(false) }
  }
  const [inventory, setInventory] = useState<Inventory>({ assets: [], paths: [] })
  const [cloud, setCloud] = useState<Instance[]>([])
  const [warning, setWarning] = useState('')
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')
  const [source, setSource] = useState<string>()
  const [role, setRole] = useState<Role>()
  const [line, setLine] = useState<string>()
  const [editing, setEditing] = useState<Asset>()
  const [pathOpen, setPathOpen] = useState(false)
  const [currentPath, setCurrentPath] = useState<Path>()
  const [preview, setPreview] = useState<Draft>()
  const [widths, setWidths] = useState(() => parseWidths(localStorage.getItem(widthsKey)))
  const [all, setAll] = useState(false)
  const request = useRef<AbortController>()
  const syncKey = useRef<string>()
  const dragCleanup = useRef<() => void>()
  const [detailsForm] = Form.useForm<Details>()
  const [pathForm] = Form.useForm<Draft>()
  const sequence = Form.useWatch('asset_ids', pathForm) || []

  async function reload() {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    const options = { signal: controller.signal }
    const [local, aws] = await Promise.allSettled([api.get<Inventory>('/assets', options), api.get<Instance[]>('/instances', options)])
    if (controller.signal.aborted) return
    if (local.status === 'fulfilled') setInventory(local.value.data)
    if (aws.status === 'fulfilled') setCloud(aws.value.data)
    setWarning([local, aws].flatMap(result => result.status === 'rejected' ? [getErrorMessage(result.reason)] : []).join(' · '))
  }
  useEffect(() => {
    void reload()
    const timer = window.setInterval(() => { if (!document.hidden) void reload() }, 60_000)
    return () => { window.clearInterval(timer); request.current?.abort(); dragCleanup.current?.() }
  }, [])

  async function write(run: () => Promise<unknown>, done?: () => void) {
    setBusy(true)
    try { await run(); done?.(); await reload() }
    catch (error) { message.error(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  function openPath(path?: Path) {
    setCurrentPath(path)
    setPreview(undefined)
    pathForm.setFieldsValue(path ? { ...path, expected_revision: path.revision } :
      { line_name: '', path_key: '', asset_ids: [], expected_revision: 0 })
    setPathOpen(true)
  }
  const paths = inventory.paths
  const names = new Map(inventory.assets.map(asset => [asset.asset_id, asset.name]))
  const pathLabel = (ids: number[]) => ids.map(id => names.get(id) || '#' + id).join(' → ')
  const cloudIndex = new Map(cloud.map(row => [instanceKey(row.credential_id, row.region, row.name), row]))
  const rows: Row[] = inventory.assets.map(asset => {
    const key = instanceKey(asset.credential_id, asset.region, asset.name)
    const cloud = asset.source === 'aws' && asset.legacy_present ? cloudIndex.get(key) : undefined
    if (cloud) cloudIndex.delete(key)
    return { key: 'asset-' + asset.asset_id, asset, cloud, name: asset.name, region: asset.region, source: asset.ctyun ? 'ctyun' : asset.source }
  })
  for (const [key, cloud] of cloudIndex) rows.push({ key, cloud, name: cloud.name, region: cloud.region, source: 'aws' })
  const members = new Set(paths.filter(path => path.active && path.line_name === line).flatMap(path => path.asset_ids))
  const query = search.trim().toLowerCase()
  const filtered = rows.filter(row => (!source || source === row.source) &&
    (!role || row.asset?.roles.includes(role)) && (!line || row.asset && members.has(row.asset.asset_id)) &&
    [row.name, row.region, row.asset?.address, row.asset?.last_ip, row.asset?.details.country, row.asset?.details.provider,
      row.cloud?.public_ip, ...(row.asset?.details.tags ?? [])].some(value => value?.toLowerCase().includes(query)))

  const columns: TableColumnsType<Row> = [
    { key: 'name', title: '资产', width: 185, render: (_, r) => <>{r.name} <Tag color={r.source === 'aws'?'blue':r.source === 'ctyun'?'orange':'cyan'}>{r.source === 'aws' ? 'AWS' : r.source === 'ctyun' ? '天翼云' : '第三方'}</Tag>{!r.asset && <Tag>清单候选</Tag>}{r.asset && !r.asset.legacy_present && <Tag>历史</Tag>}</> },
    { key: 'region', title: '地区 / 服务商', width: 165, render: (_, r) => [r.asset?.details.country || r.region, (r.asset?.ctyun ? '天翼云' : r.asset?.details.provider) || (r.source === 'aws' ? 'AWS' : '')].filter(Boolean).join(' · ') },
    { key: 'ip', title: '地址', width: 175, render: (_, r) => r.cloud?.public_ip || r.asset?.address || (r.asset?.last_ip ? r.asset.last_ip + '（上次）' : '—') },
    { key: 'spec', title: '配置 / 状态', width: 145, render: (_, r) => [r.cloud?.cpu_count != null && r.cloud?.ram_size_gb != null ? r.cloud.cpu_count + 'C' + r.cloud.ram_size_gb + 'G' : '', r.cloud?.state, r.asset?.ctyun?.flavor, r.asset?.ctyun?.status].filter(Boolean).join(' · ') || '—' },
    { key: 'roles', title: '角色 / 标签', width: 190, render: (_, r) => [...new Set([...(r.asset?.roles.map(item => roleNames[item]) || []), ...(r.asset?.details.tags || [])])].map(label => <Tag key={label}>{label}</Tag>) },
    { key: 'ssh', title: 'SSH / 节点', width: 150, render: (_, r) => {
      const nodes = new Set([...(r.asset?.bindings.map(([, type, id]) => JSON.stringify([type, id])) || []),
        ...(r.asset?.legacy_node ? [JSON.stringify(r.asset.legacy_node)] : [])])
      return (r.asset?.ssh_enrolled ? '已接入' : r.cloud?.login_status || r.asset?.ssh_status || '—') + ' · ' + nodes.size + ' 节点'
    } },
    { key: 'traffic', title: '流量额度 / 周期', width: 165, render: (_, r) => {
      const allowance = r.asset?.details.allowance_gb ?? r.cloud?.monthly_transfer_gb
      const day = r.asset?.details.reset_day
      return [allowance != null ? allowance + ' GB' : '', day ? '每月 ' + day + ' 日' : r.source === 'aws' ? 'UTC 月' : ''].filter(Boolean).join(' · ') || '—'
    } },
    { key: 'cost', title: '到期 / 月费用', width: 160, render: (_, r) => {
      const d = r.asset?.details
      return [d?.expires_on, d?.monthly_cost != null ? d.currency + ' ' + d.monthly_cost : ''].filter(Boolean).join(' · ') || '—'
    } },
    { key: 'actions', title: '操作', width: 145, fixed: 'right', render: (_, r) => <Space>
      {r.asset && <Button size="small" onClick={() => {
        detailsForm.setFieldsValue({ ...r.asset!.details, roles: r.asset!.roles })
        setEditing(r.asset)
      }}>编辑</Button>}
      {r.source === 'ctyun' && <Link to="/ctyun">云端</Link>}
      <Link to={r.asset?.ssh_enrolled ? '/servers' : r.source === 'aws' ? '/instances' : '/external'}>管理</Link>
    </Space> },
  ]
  const sized = columns.map(column => {
    const key = String(column.key), width = widths[key] ?? Number(column.width)
    return { ...column, width, title: <div style={{ position: 'relative' }}>{String(column.title)}
      {key !== 'actions' && <span aria-hidden style={{ position: 'absolute', right: -8, top: 0, bottom: 0, width: 8, borderRight: '1px solid #ddd', cursor: 'col-resize', touchAction: 'none' }}
        onPointerDown={event => {
          event.preventDefault()
          dragCleanup.current?.()
          const start = event.clientX
          let next = width
          const move = (e: PointerEvent) => { next = clampWidth(width + e.clientX - start); setWidths(old => ({ ...old, [key]: next })) }
          const stop = () => {
            window.removeEventListener('pointermove', move)
            window.removeEventListener('pointerup', stop)
            window.removeEventListener('pointercancel', stop)
            localStorage.setItem(widthsKey, JSON.stringify({ ...parseWidths(localStorage.getItem(widthsKey)), [key]: next }))
            dragCleanup.current = undefined
          }
          dragCleanup.current = stop
          window.addEventListener('pointermove', move)
          window.addEventListener('pointerup', stop)
          window.addEventListener('pointercancel', stop)
        }} />}
    </div> }
  })

  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>{unified?'统一实例列表':'资产与线路'}</h2>
    {warning && <Alert type="warning" message={warning} />}
    <Space wrap>
      <Input.Search allowClear placeholder="搜索资产、地址或标签" onChange={e => setSearch(e.target.value)} />
      <Select allowClear placeholder="来源" style={{ width: 115 }} value={source} onChange={setSource} options={[{ value: 'aws', label: 'AWS' }, { value: 'ctyun', label: '天翼云' }, { value: 'external', label: '第三方' }]} />
      <Select allowClear placeholder="角色" style={{ width: 115 }} value={role} onChange={setRole} options={Object.entries(roleNames).map(([value, label]) => ({ value, label }))} />
      <Select allowClear placeholder="线路" style={{ width: 150 }} value={line} onChange={setLine} options={[...new Set(paths.filter(path => path.active).map(path => path.line_name))].map(value => ({ value, label: value }))} />
      <Button loading={busy} onClick={() => void write(async () => {
        syncKey.current ??= Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('')
        const { data } = await api.post<{ id: number }>('/tasks', { kind: 'asset_sync', request_key: syncKey.current })
        syncKey.current = undefined
        navigate('/tasks?id=' + data.id)
      })}>后台同步档案</Button>
      <Button onClick={() => void reload()}>刷新</Button>
      <Button onClick={() => { setCtyunPreview(undefined); setCtyunOpen(true) }}>导入天翼云清单</Button>
      <Button onClick={() => setAll(!all)}>{all ? '分页显示' : '显示全部'}</Button>
    </Space>
    <Table size="small" rowKey="key" columns={sized} dataSource={filtered} virtual={all}
      scroll={{ x: sized.reduce((sum, column) => sum + column.width, 0), ...(all ? { y: 500 } : {}) }}
      pagination={all ? false : { defaultPageSize: 50, showSizeChanger: true, pageSizeOptions: [50, 100, 200] }} />
    <Space><h3>线路路径</h3><Button size="small" onClick={() => openPath()}>新建路径</Button></Space>
    <Table size="small" rowKey={p => JSON.stringify([p.line_name, p.path_key, p.revision])} dataSource={paths} scroll={{ x: 650 }} columns={[
      { title: '线路 / 路径', render: (_, p) => p.line_name + ' / ' + p.path_key },
      { title: '版本', render: (_, p) => 'v' + p.revision + (p.active ? ' · 当前' : ' · 历史') },
      { title: '跳点', render: (_, p) => pathLabel(p.asset_ids) },
      { title: '操作', render: (_, p) => p.active && <Button size="small" onClick={() => openPath(p)}>调整路径</Button> },
    ]} />
    <Modal title="导入天翼云资产" open={ctyunOpen} onCancel={() => setCtyunOpen(false)}
      footer={<Space>
        <Button disabled={!ctyunText.trim() || ctyunBusy} onClick={() => void importCtyun(false)}>预览</Button>
        <Button type="primary" disabled={!ctyunPreview?.some(row => row.action === 'create' || row.action === 'unchanged' || row.action === 'review_ip_change') || ctyunBusy}
          onClick={() => void importCtyun(true)}>确认导入</Button>
      </Space>}>
      <p>粘贴清单 JSON。确认导入后，可在服务器运维中接入 SSH。</p>
      <Input.TextArea rows={6} value={ctyunText} disabled={ctyunBusy}
        placeholder='[{"account":"账号代号","region":"地域","instance_id":"实例ID","name":"主机名","ip":"192.0.2.10"}]'
        onChange={e => { setCtyunText(e.target.value); setCtyunPreview(undefined) }} />
      {ctyunPreview && <ul style={{ maxHeight: 180, overflow: 'auto' }}>
        {ctyunPreview.map((row, index) => <li key={index}>{row.instance_id} · {({
          create: '待新增', created: '已新增', unchanged: '已匹配', review_ip_change: 'IP 变化待核对',
          review_existing_external: '已有外部资产待核对', review: '映射待核对',
        } as Record<string, string>)[row.action] ?? row.action}</li>)}
      </ul>}
    </Modal>
    <Modal forceRender title="编辑资产" open={!!editing} onCancel={() => setEditing(undefined)} confirmLoading={busy} onOk={() => detailsForm.submit()}>
      {!!editing?.address_history.length && <details><summary>地址历史</summary>
        {editing.address_history.map(item => <div key={item.observed_at + item.address}>{item.address} · {new Date(item.observed_at).toLocaleString()}</div>)}
      </details>}
      <Form form={detailsForm} layout="vertical" onFinish={values => editing && void write(
        () => api.put('/assets/' + editing.asset_id + '/details', { ...values, expires_on: values.expires_on || null, currency: (values.currency || '').toUpperCase() }),
        () => setEditing(undefined))}>
        <Space wrap>
          <Form.Item name="provider" label="服务商"><Input maxLength={64} /></Form.Item>
          <Form.Item name="country" label="国家或地区"><Input maxLength={64} /></Form.Item>
          <Form.Item name="expires_on" label="到期日"><Input type="date" /></Form.Item>
          <Form.Item name="monthly_cost" label="月费用"><InputNumber min={0} precision={2} /></Form.Item>
          <Form.Item name="currency" label="币种"><Input placeholder="CNY" maxLength={3} /></Form.Item>
          <Form.Item name="allowance_gb" label="月流量额度 GB"><InputNumber min={0} /></Form.Item>
          <Form.Item name="reset_day" label="流量重置日"><InputNumber min={1} max={31} precision={0} /></Form.Item>
        </Space>
        <Form.Item name="roles" label="角色"><Select mode="multiple" options={Object.entries(roleNames).map(([value, label]) => ({ value, label }))} /></Form.Item>
        <Form.Item name="tags" label="标签"><Select mode="tags" maxCount={20} /></Form.Item>
      </Form>
    </Modal>
    <Modal forceRender title="编辑路径" open={pathOpen} confirmLoading={busy} okText={preview ? '保存版本' : '预览'}
      onCancel={() => { setPathOpen(false); setPreview(undefined) }}
      onOk={() => preview ? void write(() => api.post('/assets/paths', preview), () => { setPathOpen(false); setPreview(undefined) }) : pathForm.submit()}>
      <Form form={pathForm} layout="vertical" disabled={!!preview} onFinish={setPreview}>
        <Form.Item name="expected_revision" hidden><InputNumber /></Form.Item>
        <Form.Item name="line_name" label="线路名称" rules={[{ required: true }]}><Input maxLength={100} disabled={!!currentPath || !!preview} /></Form.Item>
        <Form.Item name="path_key" label="路径名称" rules={[{ required: true }]}><Input maxLength={100} disabled={!!currentPath || !!preview} /></Form.Item>
        <Form.Item name="asset_ids" label="依次添加入口、中转、落地" rules={[{ required: true, type: 'array', min: 2 }]}>
          <Select mode="multiple" showSearch optionFilterProp="label" maxCount={64}
            options={inventory.assets.filter(asset => asset.legacy_present).map(asset => ({ value: asset.asset_id, label: asset.name + ' · ' + asset.region }))} />
        </Form.Item>
        {sequence.map((id, index) => <div key={id}><Space>{index + 1}. {names.get(id) || '#' + id}
          <Button size="small" disabled={!!preview || index === 0} onClick={() => {
            const next = [...sequence]
            next[index] = sequence[index - 1]
            next[index - 1] = id
            pathForm.setFieldValue('asset_ids', next)
          }}>上移</Button>
        </Space></div>)}
      </Form>
      {preview && <Alert message={'新版本 · ' + pathLabel(preview.asset_ids)} description={currentPath ? '当前 · ' + pathLabel(currentPath.asset_ids) : undefined}
        action={<Button size="small" onClick={() => setPreview(undefined)}>继续编辑</Button>} />}
    </Modal>
  </Space>
}
