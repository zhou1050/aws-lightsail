import SshTerminal from '../components/SshTerminal'
import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Switch, Table, message } from 'antd'
import api, { getErrorMessage, type Instance, type ExternalNode, type V2Node } from '../api/client'
type Profile = { id: number; source: string; name: string; region: string; node_id?: number; checked_at?: string; scheduled: boolean; summary?: { alerts?: string[]; bbr?: string } }
export default function ServerOpsPage() {
  const [rows, setRows] = useState<Profile[]>([])
  const [instances, setInstances] = useState<Instance[]>([])
  const [external, setExternal] = useState<ExternalNode[]>([])
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [terminal, setTerminal] = useState<Profile>()
  const [report, setReport] = useState<object>()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const source = Form.useWatch('source', form)
  const externalId = Form.useWatch('external_id', form)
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
    <h2>服务器运维</h2>
    <Button type="primary" onClick={() => { form.resetFields(); setOpen(true) }}>接入服务器</Button>
    <Table size="small" rowKey="id" dataSource={rows} loading={busy} scroll={{ x: 780 }} columns={[
      { title: '服务器', render: (_, r) => r.name + ' · ' + r.region },
      { title: '来源', render: (_, r) => r.source === 'aws' ? 'AWS Lightsail' : '第三方' },
      { title: '节点', dataIndex: 'node_id' },
      { title: '最近巡检', render: (_, r) => r.checked_at ? new Date(r.checked_at).toLocaleString() : '未检查' },
      { title: '巡检结果', render: (_, r) => r.summary?.alerts?.join('；') || (r.checked_at ? '未发现异常' : '—') },
      { title: '操作', render: (_, r) => <Space wrap><Button size="small" onClick={() => setTerminal(r)}>SSH 登录</Button><Button size="small" onClick={() => void operate(r.id, 'diagnose')}>一键诊断</Button>
        <Button size="small" onClick={() => Modal.confirm({ title: '为 ' + r.name + ' 启用 BBR？', onOk: () => operate(r.id, 'bbr') })}>启用 BBR</Button></Space> },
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
        <Form.Item name="fingerprint" label="经独立核对的 SSH 主机 SHA256 指纹" rules={[{required:true}]}><Input placeholder="SHA256:…" /></Form.Item>
        <Form.Item name="node_id" label="关联已有 XiaoV2board v2node"><Select allowClear options={nodes.map(r => ({value:r.id,label:r.name+' #'+r.id}))} /></Form.Item>
        <Space wrap><Form.Item name="tlsName" label="证书域名（可选）"><Input /></Form.Item><Form.Item name="tlsPort" label="TLS 端口"><InputNumber min={1} max={65535} /></Form.Item></Space>
        <Form.Item name="scheduled" valuePropName="checked" label="每 5 分钟巡检"><Switch /></Form.Item>
      </Form>
    </Modal>
    <Modal title="诊断结果" open={!!report} onCancel={() => setReport(undefined)} footer={null} width={850}>
      <Alert message="日志为近期样本，证书检查显示实际提供的证书有效期。" />
      <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:'60vh',overflow:'auto'}}>{JSON.stringify(report,null,2)}</pre>
    </Modal>
  </Space>
}

