import { Alert, Button, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useEffect, useState } from 'react'
import dayjs from 'dayjs'
import api, { DnsmgrDomain, DnsmgrRecord, EntryPoint, getErrorMessage } from '../api/client'
import StatusDot from '../components/StatusDot'
import { entryStatusMeta } from '../utils/status'

type EntryForm = {
  name: string
  host: string
  service_port: number
  probe_port?: number | null
  management_mode: 'direct' | 'dns'
  dnsmgr_domain_id?: number | null
  dnsmgr_record_id?: string | null
  transport: 'tcp' | 'udp'
  note?: string | null
}

const fqdn = (domain: string, record: string) => {
  const normalizedDomain = domain.replace(/\.$/, '')
  const normalizedRecord = record.replace(/\.$/, '')
  if (!normalizedRecord || normalizedRecord === '@') return normalizedDomain
  if (normalizedRecord === normalizedDomain || normalizedRecord.endsWith(`.${normalizedDomain}`)) {
    return normalizedRecord
  }
  return `${normalizedRecord}.${normalizedDomain}`
}

export default function EntriesPage() {
  const [items, setItems] = useState<EntryPoint[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState<EntryPoint | null>(null)
  const [open, setOpen] = useState(false)
  const [domains, setDomains] = useState<DnsmgrDomain[]>([])
  const [records, setRecords] = useState<DnsmgrRecord[]>([])
  const [loadingDomains, setLoadingDomains] = useState(false)
  const [loadingRecords, setLoadingRecords] = useState(false)
  const [form] = Form.useForm<EntryForm>()
  const managementMode = Form.useWatch('management_mode', form) || 'direct'

  const load = async () => {
    setLoading(true)
    try {
      const res = await api.get<EntryPoint[]>('/entries')
      setItems(res.data)
    } catch (err) {
      message.error(getErrorMessage(err, '读取入口池失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [])

  const loadDomains = async () => {
    setLoadingDomains(true)
    try {
      const res = await api.get<{ domains: DnsmgrDomain[] }>('/integrations/dnsmgr/domains')
      setDomains(res.data.domains || [])
      return res.data.domains || []
    } catch (err) {
      setDomains([])
      message.error(getErrorMessage(err, '读取 dnsmgr 域名失败'))
      return []
    } finally {
      setLoadingDomains(false)
    }
  }

  const loadRecords = async (domainId: number) => {
    setLoadingRecords(true)
    try {
      const res = await api.get<{ records: DnsmgrRecord[] }>(
        `/integrations/dnsmgr/domains/${domainId}/records`,
      )
      const aRecords = (res.data.records || []).filter(
        (record) => String(record.Type).toUpperCase() === 'A',
      )
      setRecords(aRecords)
      return aRecords
    } catch (err) {
      setRecords([])
      message.error(getErrorMessage(err, '读取 dnsmgr A 记录失败'))
      return []
    } finally {
      setLoadingRecords(false)
    }
  }

  const edit = async (entry?: EntryPoint) => {
    setEditing(entry || null)
    setRecords([])
    form.setFieldsValue(
      entry
        ? { ...entry, management_mode: entry.management_mode || 'direct', transport: entry.transport || 'tcp' }
        : { service_port: 443, probe_port: null, management_mode: 'direct', transport: 'tcp' },
    )
    setOpen(true)
    if (entry?.management_mode === 'dns' && entry.dnsmgr_domain_id) {
      await loadDomains()
      await loadRecords(entry.dnsmgr_domain_id)
    }
  }

  const save = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      if (editing) await api.put(`/entries/${editing.id}`, values)
      else await api.post('/entries', values)
      message.success(editing ? '入口已更新并重新探活' : '入口已添加并完成首次探活')
      setOpen(false)
      form.resetFields()
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '保存入口失败'))
    } finally {
      setSaving(false)
    }
  }

  const probe = async (entry: EntryPoint) => {
    try {
      const res = await api.post<EntryPoint>(`/entries/${entry.id}/probe`)
      message[res.data.status === 'healthy' ? 'success' : 'warning'](
        res.data.status === 'healthy' ? '入口可达' : '入口不可达',
      )
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '探活失败'))
    }
  }

  const remove = async (entry: EntryPoint) => {
    try {
      await api.delete(`/entries/${entry.id}`)
      message.success('入口已删除')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '删除失败'))
    }
  }

  return (
    <>
      <Space style={{ width: '100%', justifyContent: 'space-between', marginBottom: 16 }}>
        <div>
          <Typography.Title level={2} style={{ margin: 0 }}>入口池</Typography.Title>
          <Typography.Text type="secondary">入口可使用任意外部 IP 或域名；系统定时探活，封锁时优先切到健康备用入口。</Typography.Text>
        </div>
        <Button type="primary" onClick={() => void edit()}>添加入口</Button>
      </Space>
      <Table<EntryPoint>
        rowKey="id"
        loading={loading}
        dataSource={items}
        pagination={{ pageSize: 20 }}
        columns={[
          { title: '名称', dataIndex: 'name' },
          {
            title: '模式',
            render: (_, row) => row.management_mode === 'dns'
              ? <Tag color="blue">DNS 托管</Tag>
              : <Tag>直连</Tag>,
          },
          { title: '地址', render: (_, row) => `${row.host}:${row.service_port}` },
          { title: '探测端口', render: (_, row) => row.probe_port || row.service_port },
          {
            title: '协议类型',
            render: (_, row) => row.transport === 'udp'
              ? <Tag color="purple">UDP · 按 IP 探活</Tag>
              : <Tag>TCP</Tag>,
          },
          {
            title: '状态', dataIndex: 'status',
            render: (value) => {
              const meta = entryStatusMeta[value] || entryStatusMeta.unknown
              return <StatusDot color={meta.color} label={meta.label} />
            },
          },
          { title: '最近探活', render: (_, row) => row.last_probe_at ? dayjs(row.last_probe_at).format('YYYY-MM-DD HH:mm:ss') : '-' },
          { title: '备注', dataIndex: 'note', ellipsis: true },
          {
            title: '操作',
            render: (_, row) => (
              <Space>
                <Button size="small" onClick={() => void probe(row)}>探活</Button>
                <Button size="small" onClick={() => void edit(row)}>编辑</Button>
                <Popconfirm title="确认删除这个入口？" onConfirm={() => void remove(row)}>
                  <Button size="small" danger>删除</Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
      <Modal title={editing ? '编辑入口' : '添加入口'} open={open} confirmLoading={saving} onOk={() => void save()} onCancel={() => setOpen(false)} destroyOnClose>
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}><Input placeholder="香港入口 1" /></Form.Item>
          <Form.Item name="management_mode" label="托管模式" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'direct', label: '直连（切换时更新面板节点）' },
                { value: 'dns', label: 'DNS 托管（切换时只更新 dnsmgr）' },
              ]}
              onChange={(value) => {
                form.setFieldsValue({
                  management_mode: value,
                  host: value === 'dns' ? '' : form.getFieldValue('host'),
                  dnsmgr_domain_id: null,
                  dnsmgr_record_id: null,
                })
                setRecords([])
                if (value === 'dns') void loadDomains()
              }}
            />
          </Form.Item>
          {managementMode === 'dns' ? (
            <>
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
                message="面板节点 Host 将始终保持这个域名"
                description="故障恢复时系统先更换并探测 AWS 新 IP，再让 dnsmgr 更新所选 A 记录；不会修改面板节点。"
              />
              <Form.Item
                name="dnsmgr_domain_id"
                label="托管域名"
                rules={[{ required: true, message: '请选择 dnsmgr 域名' }]}
              >
                <Select
                  showSearch
                  loading={loadingDomains}
                  optionFilterProp="label"
                  options={domains.map((domain) => ({
                    value: Number(domain.id),
                    label: domain.typename ? `${domain.name}（${domain.typename}）` : domain.name,
                  }))}
                  onChange={(domainId) => {
                    form.setFieldsValue({ dnsmgr_record_id: null, host: '' })
                    void loadRecords(domainId)
                  }}
                />
              </Form.Item>
              <Form.Item
                name="dnsmgr_record_id"
                label="A 记录"
                rules={[{ required: true, message: '请选择 dnsmgr A 记录' }]}
              >
                <Select
                  showSearch
                  loading={loadingRecords}
                  optionFilterProp="label"
                  options={records.map((record) => {
                    const domain = domains.find(
                      (item) => Number(item.id) === Number(form.getFieldValue('dnsmgr_domain_id')),
                    )
                    const host = fqdn(domain?.name || '', record.Name)
                    const value = Array.isArray(record.Value) ? record.Value.join(', ') : record.Value
                    return {
                      value: String(record.RecordId),
                      label: `${host} → ${value}${record.LineName ? `（${record.LineName}）` : ''}`,
                    }
                  })}
                  onChange={(recordId) => {
                    const record = records.find(
                      (item) => String(item.RecordId) === String(recordId),
                    )
                    const domain = domains.find(
                      (item) => Number(item.id) === Number(form.getFieldValue('dnsmgr_domain_id')),
                    )
                    if (record && domain) form.setFieldValue('host', fqdn(domain.name, record.Name))
                  }}
                />
              </Form.Item>
              <Form.Item name="host" label="节点固定域名" rules={[{ required: true }]}>
                <Input readOnly />
              </Form.Item>
            </>
          ) : (
            <Form.Item name="host" label="Host" rules={[{ required: true }]}>
              <Input placeholder="203.0.113.10 或 entry.example.com" />
            </Form.Item>
          )}
          <Space align="start">
            <Form.Item name="service_port" label="服务端口" rules={[{ required: true }]}><InputNumber min={1} max={65535} /></Form.Item>
            <Form.Item name="probe_port" label="探测端口" extra="留空则使用服务端口"><InputNumber min={1} max={65535} /></Form.Item>
          </Space>
          <Form.Item
            name="transport"
            label="节点协议类型"
            rules={[{ required: true }]}
            extra="UDP（Hysteria2/TUIC）入口只监听 UDP，探活按 IP 是否被封判断：TCP 连上或被拒绝都算可达，只有超时算不可达。"
          >
            <Select options={[
              { value: 'tcp', label: 'TCP（VLESS / AnyTLS 等）' },
              { value: 'udp', label: 'UDP（Hysteria2 / TUIC）' },
            ]} />
          </Form.Item>
          <Form.Item name="note" label="备注"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>
    </>
  )
}
