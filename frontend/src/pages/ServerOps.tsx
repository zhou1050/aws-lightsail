import { useNavigate } from 'react-router-dom'
import SshTerminal from '../components/SshTerminal'
import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Checkbox, Dropdown, Form, Input, InputNumber, Modal, Select, Space, Switch, Table, Tag, Collapse, message } from 'antd'
import api, { getErrorMessage, type Instance, type ExternalNode, type V2Node } from '../api/client'
type Report = {
  ssh?: string; error?: string; service_scan?: string; bbr?: string; listeners?: string
  units?: { unit: string; state: string; restarts?: string; log_matches?: number | null; log_categories?: Record<string, number>; log?: string }[]
  certificates?: { port: number; name: string; status: string; expires_at?: string }[]
}
const categories: Record<string, string> = { limit: '限额／限流', auth: '认证／权限', tls: 'TLS／证书', other: '其他报错' }
function Status({ label, level }: { label: string; level: 'good' | 'warn' | 'bad' | 'unknown' }) {
  return <Tag color={{ good: 'success', warn: 'warning', bad: 'error', unknown: 'default' }[level]}>{label}</Tag>
}
function Diagnosis({ report, compact = false }: { report: Report; compact?: boolean }) {
  const units = report.units || [], certs = report.certificates || []
  if (!report.ssh) return <Status label={report.bbr === 'bbr' ? 'BBR 已启用' : '等待巡检'} level={report.bbr === 'bbr' ? 'good' : 'unknown'} />
  const details = <Space wrap>
    <Status label={report.ssh === 'ok' ? 'SSH 正常' : 'SSH 连接失败'} level={report.ssh === 'ok' ? 'good' : 'bad'} />
    {report.ssh === 'ok' && <>
      {!units.length && <Status label={report.service_scan === 'ok' ? '未发现服务' : '服务状态未知'} level={report.service_scan === 'ok' ? 'warn' : 'unknown'} />}
      {units.map(u => <Status key={u.unit} label={u.unit + (u.state === 'active' ? ' 运行中' : u.state === 'unknown' ? ' 状态未知' : ' 未运行（' + u.state + '）')} level={u.state === 'active' ? 'good' : u.state === 'unknown' ? 'unknown' : 'bad'} />)}
      {!certs.length && <Status label="证书未配置检查" level="unknown" />}
      {certs.map(c => <Status key={c.name + c.port} label={c.port + ' ' + ({valid:'证书有效期正常',expired:'证书已过期',expiring:'证书即将过期',unverified:'TLS 检查失败'}[c.status] || '证书状态未知')} level={c.status === 'valid' ? 'good' : c.status === 'expired' ? 'bad' : 'warn'} />)}
      {units.some(u => (u.log_matches || 0) > 0) && <Status label="近期日志有异常" level="warn" />}
      {units.some(u => u.log_matches == null) && <Status label="日志样本不足" level="unknown" />}
    </>}
  </Space>
  if (compact) return details
  return <Space direction="vertical" style={{ width: '100%' }}>
    {details}
    {report.error && <Alert type="error" message={report.error} />}
    {certs.map(c => <div key={c.name + c.port}>{c.name}:{c.port} · {c.expires_at ? '有效期至 ' + new Date(c.expires_at).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'}) : '未取得证书'}</div>)}
    {units.map(u => <div key={u.unit}>
      <strong>{u.unit}</strong> · 重启次数 {u.restarts ?? '未知'} · 日志样本 {u.log_matches == null ? '无可用数据' : '命中 ' + u.log_matches + ' 条'}
      <div>{Object.entries(u.log_categories || {}).filter(([, n]) => n > 0).map(([key, n]) => <Tag color="warning" key={key}>{categories[key] || key} {n} 条</Tag>)}</div>
    </div>)}
    {(units.some(u => u.log) || report.listeners) && <Collapse size="small" items={[
      ...units.filter(u => u.log).map(u => ({ key: u.unit, label: u.unit + ' 近期日志', children: <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 280, overflow: 'auto' }}>{u.log}</pre> })),
      ...(report.listeners ? [{ key:'listeners', label:'监听端口', children:<pre style={{overflow:'auto'}}>{report.listeners}</pre> }] : []),
    ]} />}
  </Space>
}
type Profile = { id: number; source: string; name: string; region: string; node_id?: number; checked_at?: string; scheduled: boolean; summary?: Report }
type ProgramRevision = { id: number; observed_at: string; metadata: Record<string, unknown>; changes: Record<string, unknown> }

export default function ServerOpsPage() {
  const navigate = useNavigate()
  const [selected, setSelected] = useState<number[]>([])
  const [confirmBatch, setConfirmBatch] = useState(false)
  const submitting = useRef(false)
  const batchIntent = useRef<{ signature: string; key: string }>()
  async function submitBatch() {
    if (submitting.current || !selected.length || selected.length > 500) return
    submitting.current = true
    setBusy(true)
    const target_ids = [...selected].sort((a, b) => a - b)
    const signature = JSON.stringify(target_ids)
    if (batchIntent.current?.signature !== signature) {
      batchIntent.current = { signature, key: Array.from(crypto.getRandomValues(new Uint32Array(4)),
        n => n.toString(16).padStart(8, '0')).join('') }
    }
    try {
      const { data } = await api.post<{ id: number }>('/tasks', {
        kind: 'diagnose', target_ids, request_key: batchIntent.current.key,
      })
      batchIntent.current = undefined
      setConfirmBatch(false)
      navigate('/tasks?id=' + data.id)
    } catch (error) {
      message.error(getErrorMessage(error))
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }
  const [rows, setRows] = useState<Profile[]>([])
  const [instances, setInstances] = useState<Instance[]>([])
  const [external, setExternal] = useState<ExternalNode[]>([])
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [terminal, setTerminal] = useState<Profile>()
  const [maintenance, setMaintenance] = useState<{ id: number; version: number; monitor_bound?: boolean; days_until_expiry?: number; maintenance_until?: string }>()
  const [maintenanceBusy, setMaintenanceBusy] = useState(false)
  const maintenanceRequest = useRef<string>()
  async function previewMaintenance(id: number) {
    try {
      const { data } = await api.get('/maintenance/' + id + '/preview')
      maintenanceRequest.current = undefined
      setMaintenance({ ...data, id })
    } catch (error) { message.error(getErrorMessage(error)) }
  }
  async function submitMaintenance() {
    if (!maintenance || maintenanceBusy) return
    setMaintenanceBusy(true)
    try {
      maintenanceRequest.current ??= Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('')
      const { data } = await api.post('/tasks', { kind: 'maintenance_check', target_ids: [maintenance.id], request_key: maintenanceRequest.current })
      window.location.assign('/tasks?id=' + data.id)
    } catch (error) { message.error(getErrorMessage(error)) }
    finally { setMaintenanceBusy(false) }
  }
  const [programs, setPrograms] = useState<ProgramRevision[]>()
  const [scanTask, setScanTask] = useState<number>()
  async function inspectPrograms(id: number) {
    try {
      const { data } = await api.get<{ history: ProgramRevision[] }>('/program-inventory/' + id)
      setPrograms(data.history)
    } catch (error) { message.error(getErrorMessage(error)) }
  }
  async function queueProgramScan(id: number) {
    try {
      const request_key = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('')
      const { data } = await api.post<{ id: number }>('/tasks', { kind: 'program_scan', target_ids: [id], request_key })
      setScanTask(data.id)
    } catch (error) { message.error(getErrorMessage(error)) }
  }
  const [report, setReport] = useState<Report>()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const source = Form.useWatch('source', form)
  const externalId = Form.useWatch('external_id', form)
  const selectedInstance = instances[Form.useWatch('instance', form)]
  const host = Form.useWatch('host', form)?.trim()
  const port = Form.useWatch('port', form) ?? 22
  const [fingerprintHint, setFingerprintHint] = useState('')
  useEffect(() => {
    if (!open) return
    form.setFieldsValue({ fingerprint: undefined, fingerprintConfirmed: false })
    const target = source === 'aws'
      ? selectedInstance && { source, credential_id: selectedInstance.credential_id, region: selectedInstance.region, name: selectedInstance.name }
      : (externalId || host) && { source: 'external', external_id: externalId, host: externalId ? undefined : host, port }
    if (!target) {
      setFingerprintHint('')
      return
    }
    const controller = new AbortController()
    setFingerprintHint('正在读取 SSH 主机指纹…')
    const timer = window.setTimeout(async () => {
      try {
        const { data } = await api.post<{ fingerprint: string }>('/server-ops/fingerprint', target, { signal: controller.signal })
        if (controller.signal.aborted) return
        if (!form.getFieldValue('fingerprint')) form.setFieldValue('fingerprint', data.fingerprint)
        setFingerprintHint('请与服务商控制台或已有可信记录核对。')
      } catch (error) {
        if (!controller.signal.aborted) setFingerprintHint(getErrorMessage(error) + ' 可手动填写已核对的指纹。')
      }
    }, 400)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [open, source, externalId, host, port, selectedInstance, form])

  const load = () => api.get<Profile[]>('/server-ops').then(r => setRows(r.data)).catch(e => message.error(getErrorMessage(e)))
  useEffect(() => {
    void load()
    void api.get<Instance[]>('/instances').then(r => setInstances(r.data)).catch(() => {})
    void api.get<ExternalNode[]>('/external-nodes').then(r => setExternal(r.data)).catch(() => {})
    void api.get<{ nodes: V2Node[] }>('/integrations/xiaov2board/nodes').then(r => setNodes(r.data.nodes.filter(n => n.type === 'v2node'))).catch(() => {})
  }, [])
  const enroll = async (values: Record<string, any>) => {
    setBusy(true)
    try {
      const instance = instances[values.instance]
      const target = values.source === 'aws' ? {
        source: 'aws', credential_id: instance.credential_id, region: instance.region, name: instance.name,
      } : { source: 'external', external_id: values.external_id, host: values.host, name: values.name, port: values.port }
      const fingerprint = values.fingerprint.trim()
      await api.post('/server-ops/enroll', { ...target, username: values.username, password: values.password || undefined, aws_auth: values.aws_auth,
        fingerprint, scheduled: values.scheduled, ...(values.node_id ? { node_id: values.node_id } : {}),
        tls: values.tlsName ? [{ name: values.tlsName, port: values.tlsPort }] : [] })
      setOpen(false); form.resetFields(); await load()
    } catch (e) { message.error(getErrorMessage(e)) } finally { setBusy(false) }
  }
  const operate = async (id: number, action: 'diagnose' | 'bbr') => {
    setBusy(true)
    try { const r = await api.post('/server-ops/' + id + '/' + action, action === 'bbr' ? { confirmed: true } : undefined); setReport(r.data); await load() }
    catch (e) { message.error(getErrorMessage(e)) } finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <SshTerminal profileId={terminal?.id} instance={terminal as Instance | undefined ?? null} onClose={() => setTerminal(undefined)} />
    {scanTask && <a href={'/tasks?id=' + scanTask}>查看程序识别任务 #{scanTask}</a>}
    <Modal title="程序与配置档案" open={programs !== undefined} onCancel={() => setPrograms(undefined)} footer={null} width={760}>
      {!programs?.length && '暂无程序档案，请先提交识别任务。'}
      {programs?.map((revision, index) => <details key={revision.id} open={index === 0}>
        <summary>{new Date(revision.observed_at).toLocaleString()} · 版本 #{revision.id}</summary>
        <pre style={{ overflow: 'auto', maxHeight: 330 }}>{JSON.stringify(index === 0 ? revision.metadata : revision.changes, null, 2)}</pre>
        {index === 0 && <details><summary>与上版差异</summary><pre style={{ overflow: 'auto', maxHeight: 240 }}>{JSON.stringify(revision.changes, null, 2)}</pre></details>}
      </details>)}
    </Modal>
    <Modal title={'只读维护预检 · v' + (maintenance?.version ?? '')} open={!!maintenance}
      onCancel={() => setMaintenance(undefined)} onOk={() => void submitMaintenance()} okText="提交预检" confirmLoading={maintenanceBusy}>
      <p>检查时钟同步、磁盘、内存、BBR、软件包、journal 占用以及 logrotate 配置可读性。</p>
      <p>监控关联 {maintenance?.monitor_bound == null ? '未知' : maintenance.monitor_bound ? '已关联' : '未关联'} · 距到期 {maintenance?.days_until_expiry ?? '—'} 天</p>
      <p>现有维护窗口 {maintenance?.maintenance_until ?? '—'}</p>
      <p>保留策略参考为 journal 14 天、logrotate 每日轮转并保留 14 份。预检只读取状态。</p>
    </Modal>
    <h2>服务器运维</h2>
    <Space wrap size={6}>
      <Button type="primary" onClick={() => { form.resetFields(); setOpen(true) }}>接入服务器</Button>
      <Button size="small" disabled={busy || !rows.length || rows.length > 500}
        onClick={() => setSelected(rows.map(r => r.id))}>跨页全选（{rows.length}）</Button>
      <Button size="small" disabled={!selected.length || busy} onClick={() => setSelected([])}>清空选择</Button>
      <Button size="small" type="primary" disabled={busy || !selected.length || selected.length > 500}
        onClick={() => setConfirmBatch(true)}>批量巡检（{selected.length}）</Button>
      {rows.length > 500 && <span>每批最多 500 台，请分批勾选</span>}
    </Space>
    <Modal title="批量 SSH 巡检" open={confirmBatch} okText="提交巡检" confirmLoading={busy}
      onCancel={() => { if (!busy) setConfirmBatch(false) }} onOk={submitBatch}>
      <p>将对 {selected.length} 台已接入服务器执行一次只读巡检。后台运行，不更改定时设置。</p>
      <div style={{ maxHeight: 220, overflow: 'auto' }}>{rows.filter(r => selected.includes(r.id)).map(r =>
        <div key={r.id}>#{r.id} · {r.name} · {r.region} · {r.source === 'aws' ? 'AWS' : '第三方'}</div>)}</div>
    </Modal>
    <Table size="small" rowKey="id" dataSource={rows}
      rowSelection={{ selectedRowKeys: selected, onChange: keys => setSelected(keys.map(Number)) }}
      pagination={{ defaultPageSize: 50, showSizeChanger: true, pageSizeOptions: [50, 100, 200] }} loading={busy} scroll={{ x: 780 }} columns={[
      { title: '服务器', render: (_, r) => r.name + ' · ' + r.region },
      { title: '来源', render: (_, r) => r.source === 'aws' ? 'AWS Lightsail' : '第三方' },
      { title: '节点', dataIndex: 'node_id' },
      { title: '最近巡检', render: (_, r) => r.checked_at ? new Date(r.checked_at).toLocaleString() : '未检查' },
      { title: '巡检结果', render: (_, r) => <Diagnosis report={r.summary || {}} compact /> },
      { title: '操作', width: 208, render: (_, r) => <Space size={4}>
        <Button size="small" onClick={() => setTerminal(r)}>SSH 登录</Button>
        <Button size="small" onClick={() => void operate(r.id, 'diagnose')}>一键诊断</Button>
        <Dropdown trigger={['click']} menu={{ items: [
          { key: 'scan', label: '识别程序', onClick: () => void queueProgramScan(r.id) },
          { key: 'profile', label: '配置档案', onClick: () => void inspectPrograms(r.id) },
          { key: 'maintenance', label: '维护预检', onClick: () => void previewMaintenance(r.id) },
          { type: 'divider' },
          { key: 'bbr', label: '启用 BBR', onClick: () => Modal.confirm({
            title: '为 ' + r.name + ' 启用 BBR？', onOk: () => operate(r.id, 'bbr'),
          }) },
        ] }}><Button size="small">更多</Button></Dropdown>
      </Space> },
    ]} />
    <Modal title="接入服务器" open={open} onCancel={() => !busy && setOpen(false)} onOk={() => form.submit()} confirmLoading={busy}>
      <Form form={form} layout="vertical" onFinish={enroll} initialValues={{ source: 'external', username: 'root', port: 22, aws_auth: 'saved', tlsPort: 443, scheduled: false }}>
        <Form.Item label="来源" name="source"><Select options={[{ value: 'external', label: '第三方' }, { value: 'aws', label: 'AWS Lightsail' }]} /></Form.Item>
        {source === 'aws' ? <>
          <Form.Item name="instance" label="实例" rules={[{ required: true }]}><Select showSearch optionFilterProp="label" options={instances.map((r,i) => ({value:i,label:r.name+' · '+r.region+' #'+r.credential_id}))} /></Form.Item>
          <Form.Item name="aws_auth" label="登录方式"><Select options={[{value:'saved',label:'已保存的 root 密码'},{value:'aws',label:'AWS 临时密钥'}]} /></Form.Item>
        </> : <>
          <Form.Item name="external_id" label="已有外部节点"><Select allowClear options={external.map(r => ({value:r.id,label:r.name+' · '+r.external_host}))} /></Form.Item>
          {!externalId && <><Form.Item name="name" label="名称" rules={[{ required: true }]}><Input /></Form.Item><Form.Item name="host" label="SSH 地址" rules={[{ required: true }]}><Input /></Form.Item></>}
          <Space wrap><Form.Item name="port" label="SSH 端口"><InputNumber min={1} max={65535} /></Form.Item><Form.Item name="username" label="SSH 用户名"><Input /></Form.Item></Space>
          <Form.Item name="password" label="SSH 密码"><Input.Password autoComplete="new-password" /></Form.Item>
        </>}
        <Form.Item name="fingerprint" label="SSH 主机 SHA256 指纹" extra={fingerprintHint} rules={[{ required: true, pattern: /^SHA256:[a-zA-Z0-9+/]{43}$/ }]}>
          <Input placeholder="自动读取，也可手动填写" onChange={() => form.setFieldValue('fingerprintConfirmed', false)} />
        </Form.Item>
        <Form.Item name="fingerprintConfirmed" valuePropName="checked" rules={[{
          validator: (_, checked) => checked ? Promise.resolve() : Promise.reject(new Error('请先核对 SSH 主机指纹')),
        }]}>
          <Checkbox>我已通过可信来源核对指纹</Checkbox>
        </Form.Item>
        <Form.Item name="node_id" label="关联已有 XiaoV2board v2node"><Select allowClear options={nodes.map(r => ({value:r.id,label:r.name+' #'+r.id}))} /></Form.Item>
        <Space wrap><Form.Item name="tlsName" label="证书域名（可选）"><Input /></Form.Item><Form.Item name="tlsPort" label="TLS 端口"><InputNumber min={1} max={65535} /></Form.Item></Space>
        <Form.Item name="scheduled" valuePropName="checked" label="每 5 分钟巡检"><Switch /></Form.Item>
      </Form>
    </Modal>
    <Modal title="诊断结果" open={!!report} onCancel={() => setReport(undefined)} footer={null} width={850}>
      {report && <Diagnosis report={report} />}
    </Modal>
  </Space>
}

