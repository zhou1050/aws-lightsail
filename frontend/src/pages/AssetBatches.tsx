import { useEffect, useState } from 'react'
import { Alert, Button, Checkbox, Input, Select, Space, Table } from 'antd'
import api, { getErrorMessage } from '../api/client'

type Asset = { asset_id: number; name: string; region: string; legacy_present: boolean }
type Row = { asset_id: number; name: string; before: object; after: object; status: string; undo_status?: string }
type Batch = { id: number; rows: Row[]; applied_at?: string; undone_at?: string }
type Audit = { id: number; targets: number; applied_at?: string; undone_at?: string }
const statuses: Record<string, string> = {
  ready: '待提交', applied: '已修改', restored: '已恢复', conflict: '修订冲突',
  unchanged: '无变化', role_in_use: '角色仍被线路引用',
}

export default function AssetBatches() {
  const [assets, setAssets] = useState<Asset[]>([])
  const [groups, setGroups] = useState<Record<number, string>>({})
  const [audit, setAudit] = useState<Audit[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const [search, setSearch] = useState('')
  const [fields, setFields] = useState<string[]>([])
  const [tags, setTags] = useState<string[]>([])
  const [roles, setRoles] = useState<string[]>([])
  const [group, setGroup] = useState('')
  const [batch, setBatch] = useState<Batch>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function load() {
    const [inventory, memberships, history] = await Promise.all([
      api.get('/assets'), api.get('/asset-batches/groups'), api.get('/asset-batches'),
    ])
    setAssets(inventory.data.assets.filter((asset: Asset) => asset.legacy_present))
    setGroups(memberships.data)
    setAudit(history.data)
  }
  useEffect(() => { void load().catch(error => setError(getErrorMessage(error))) }, [])
  async function action(run: () => Promise<{ data: Batch }>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const response = await run()
      setBatch(response.data)
      await load()
    } catch (error) { setError(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  const filtered = assets.filter(a => [a.name, a.region, groups[a.asset_id]].some(value => value?.toLowerCase().includes(search.trim().toLowerCase())))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>批量资产编辑</h2>
    {error && <Alert type="warning" message={error} />}
    <Space wrap>
      <Input.Search placeholder="搜索资产、地区或分组" allowClear onChange={event => setSearch(event.target.value)} />
      <Button disabled={!filtered.length || filtered.length > 1000} onClick={() => setSelected(filtered.map(a => a.asset_id))}>选择全部筛选结果（{filtered.length}）</Button>
      <Button onClick={() => setSelected([])}>清除选择</Button><span>已选 {selected.length} 台</span>
    </Space>
    <Table size="small" rowKey="asset_id" dataSource={filtered} pagination={{ pageSize: 25 }}
      rowSelection={{ preserveSelectedRowKeys: true, selectedRowKeys: selected, onChange: keys => setSelected(keys.map(Number)) }}
      columns={[{ title: '资产', dataIndex: 'name' }, { title: '地区', dataIndex: 'region' },
        { title: '分组', render: (_, a) => groups[a.asset_id] || '—' }]} />
    <Checkbox.Group value={fields} onChange={setFields} options={[{ value: 'tags', label: '替换标签' },
      { value: 'group_name', label: '修改分组' }, { value: 'roles', label: '替换角色' }]} />
    <Space wrap>
      {fields.includes('tags') && <Select mode="tags" maxCount={20} value={tags} onChange={setTags} placeholder="标签" style={{ width: 190 }} />}
      {fields.includes('group_name') && <Input value={group} onChange={e => setGroup(e.target.value)} maxLength={64} placeholder="分组名称" />}
      {fields.includes('roles') && <Select mode="multiple" value={roles} onChange={setRoles} placeholder="角色" style={{ width: 190 }}
        options={[{ value: 'entry', label: '入口机' }, { value: 'relay', label: '中转机' }, { value: 'exit', label: '落地机' }]} />}
      <Button loading={busy} disabled={!fields.length || !selected.length || selected.length > 1000} onClick={() => void action(() =>
        api.post('/asset-batches/preview', { asset_ids: selected, ...(fields.includes('tags') ? { tags } : {}),
          ...(fields.includes('group_name') ? { group_name: group } : {}), ...(fields.includes('roles') ? { roles } : {}) }))}>冻结选择并预览</Button>
      <Select placeholder="查看历史批次" style={{ width: 200 }} onChange={id => void action(() => api.get('/asset-batches/' + id))}
        options={audit.map(item => ({ value: item.id, label: '#' + item.id + ' · ' + item.targets + ' 台 · ' + (item.undone_at ? '已撤销' : item.applied_at ? '已提交' : '预览') }))} />
    </Space>
    {batch && <>
      <Space wrap><strong>批次 #{batch.id} · {batch.rows.length} 台</strong>
        <Button type="primary" loading={busy} disabled={!!batch.applied_at || !batch.rows.some(row => row.status === 'ready')}
          onClick={() => void action(() => api.post('/asset-batches/' + batch.id + '/apply'))}>提交此批次</Button>
        <Button loading={busy} disabled={!batch.applied_at || !!batch.undone_at}
          onClick={() => void action(() => api.post('/asset-batches/' + batch.id + '/undo'))}>恢复此批次旧值</Button>
      </Space>
      <Table size="small" rowKey="asset_id" dataSource={batch.rows} scroll={{ x: 650 }} columns={[
        { title: '资产', dataIndex: 'name' }, { title: '原值', render: (_, r) => JSON.stringify(r.before) },
        { title: '目标值', render: (_, r) => JSON.stringify(r.after) },
        { title: '结果', render: (_, r) => statuses[r.undo_status || r.status] },
      ]} />
    </>}
  </Space>
}
