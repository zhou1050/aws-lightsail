import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Table, Tag } from 'antd'
import api, { getErrorMessage } from '../api/client'

const stages: Record<string, string> = {
  pending_enrollment: '待接入', pending_setup: '待初始化', idle: '空闲', in_use: '在用',
  maintenance: '维护', traffic_exhausted: '流量耗尽', failed: '故障', pending_retirement: '待回收', retired: '已回收',
}
const outcomes: Record<string, string> = {
  blocked: '预检阻塞', needs_review: '待补证据', simulated_pass: '模拟通过', simulated_rollback: '模拟回退',
}
type Asset = { id: number; name: string; region: string; source: string; provider: string; lifecycle: string }
type Plan = { source_id: number; target_id: number; ram_mib: number; disk_mib: number; backup_ref?: string; opens_at: string; closes_at: string; scenario: string }
type Drill = { id: number; inputs: Plan; result: { outcome: string } & Record<string, unknown>; archived_at?: string }

export default function MigrationDrills() {
  const [pool, setPool] = useState<Asset[]>([])
  const [history, setHistory] = useState<Drill[]>([])
  const [more, setMore] = useState(false)
  const [selected, setSelected] = useState<Drill>()
  const [filter, setFilter] = useState<string>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm<Plan>()
  const intent = useRef<{ signature: string; key: string }>()
  async function reload() {
    const [assets, drills] = await Promise.all([api.get<Asset[]>('/migration-drills/pool'), api.get<Drill[]>('/migration-drills')])
    setPool(assets.data)
    setHistory(drills.data)
    setMore(drills.data.length === 50)
  }
  async function older() {
    if (busy || !history.length) return
    setBusy(true)
    setError('')
    try {
      const { data } = await api.get<Drill[]>('/migration-drills', { params: { before: history[history.length - 1].id } })
      setHistory(rows => [...rows, ...data])
      setMore(data.length === 50)
    } catch (err) { setError(getErrorMessage(err)) }
    finally { setBusy(false) }
  }
  useEffect(() => { void reload().catch(error => setError(getErrorMessage(error))) }, [])
  async function run(action: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await action(); await reload() }
    catch (error) { setError(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  const options = pool.map(asset => ({ value: asset.id, label: asset.name + ' · ' + asset.region + ' · ' + stages[asset.lifecycle] }))
  const names = new Map(pool.map(a => [a.id, a.name]))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>备用池与迁移演练</h2>
    <Alert type="info" message="仅模拟，不切换服务器。架构信息须在 20 分钟内采集。备份编号仅作记录，恢复能力需另行验证。" />
    {error && <Alert type="warning" message={error} />}
    <Select allowClear placeholder="按生命周期筛选" value={filter} onChange={setFilter} style={{ width: 180 }}
      options={Object.entries(stages).map(([value, label]) => ({ value, label }))} />
    <Table size="small" rowKey="id" dataSource={pool.filter(a => !filter || a.lifecycle === filter)} scroll={{ x: 650 }} columns={[
      { title: '资产', dataIndex: 'name' }, { title: '地区', dataIndex: 'region' },
      { title: '服务商', render: (_, a) => a.provider || (a.source === 'aws' ? 'AWS' : '第三方') },
      { title: '生命周期', render: (_, a) => <Select value={a.lifecycle} disabled={busy} style={{ width: 135 }}
        options={Object.entries(stages).map(([value, label]) => ({ value, label }))}
        onChange={lifecycle => void run(() => api.put('/migration-drills/pool/' + a.id, { expected: a.lifecycle, lifecycle }))} /> },
    ]} />
    <h3>生成迁移演练</h3>
    <Form form={form} layout="vertical" initialValues={{ scenario: 'normal', ram_mib: 128, disk_mib: 512 }}
      onFinish={values => void run(async () => {
        const body = { ...values, opens_at: new Date(values.opens_at).toISOString(), closes_at: new Date(values.closes_at).toISOString() }
        const signature = JSON.stringify(body)
        if (intent.current?.signature !== signature) intent.current = { signature,
          key: Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('') }
        const { data } = await api.post<Drill>('/migration-drills', { ...body, request_key: intent.current.key })
        intent.current = undefined
        setSelected(data)
      })}>
      <Space wrap align="start">
        <Form.Item name="source_id" label="来源资产" rules={[{ required: true }]}><Select showSearch optionFilterProp="label" options={options} style={{ width: 220 }} /></Form.Item>
        <Form.Item name="target_id" label="目标资产" rules={[{ required: true }]}><Select showSearch optionFilterProp="label" options={options} style={{ width: 220 }} /></Form.Item>
        <Form.Item name="ram_mib" label="所需内存 MiB" rules={[{ required: true }]}><InputNumber min={1} precision={0} /></Form.Item>
        <Form.Item name="disk_mib" label="所需磁盘 MiB" rules={[{ required: true }]}><InputNumber min={1} precision={0} /></Form.Item>
        <Form.Item name="backup_ref" label="备份编号"><Input maxLength={128} /></Form.Item>
        <Form.Item name="opens_at" label="窗口开始（本地）" rules={[{ required: true }]}><Input type="datetime-local" /></Form.Item>
        <Form.Item name="closes_at" label="窗口结束（本地）" rules={[{ required: true }]}><Input type="datetime-local" /></Form.Item>
        <Form.Item name="scenario" label="模拟场景"><Select style={{ width: 160 }} options={[
          { value: 'normal', label: '标准流程' }, { value: 'target_fails', label: '目标复检失败' },
          { value: 'cutover_fails', label: '切换复检失败' },
        ]} /></Form.Item>
      </Space>
      <Button type="primary" htmlType="submit" loading={busy}>生成并保存演练</Button>
    </Form>
    <Table size="small" rowKey="id" dataSource={history} scroll={{ x: 650 }} columns={[
      { title: '演练', render: (_, row) => <Button type="link" onClick={() => setSelected(row)}>#{row.id} {names.get(row.inputs.source_id) || row.inputs.source_id} → {names.get(row.inputs.target_id) || row.inputs.target_id}</Button> },
      { title: '结果', render: (_, row) => <Tag>{outcomes[row.result.outcome]}{row.archived_at ? ' · 已归档' : ''}</Tag> },
      { title: '操作', render: (_, row) => <Button size="small" disabled={busy || !!row.archived_at}
        onClick={() => void run(async () => { await api.post('/migration-drills/' + row.id + '/archive') })}>归档演练</Button> },
    ]} />
    {more && <Button size="small" disabled={busy} onClick={() => void older()}>加载更早演练</Button>}
    <Modal title={'演练记录 #' + (selected?.id ?? '')} open={!!selected} footer={null} onCancel={() => setSelected(undefined)} width={760}>
      {selected && <><Tag>{outcomes[selected.result.outcome]}</Tag><pre style={{ overflow: 'auto', maxHeight: 450 }}>
        {JSON.stringify({ plan: selected.inputs, result: selected.result }, null, 2)}
      </pre></>}
    </Modal>
  </Space>
}
