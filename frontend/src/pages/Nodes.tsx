import {
  Alert,
  Button,
  Card,
  Col,
  Collapse,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import { useEffect, useState } from 'react'
import api, {
  SniEntry,
  V2Node,
  V2NodeBatchDeleteResult,
  V2NodeConfigHealth,
  V2NodeNetwork,
  V2NodeProtocol,
  getErrorMessage,
} from '../api/client'
import { nodePresets } from '../utils/nodePresets'
import { sniGuidance } from '../utils/sniGuidance'
import { fillSni, saveNodeWithSni, sniOptions } from '../utils/nodeSni'

const protocols: V2NodeProtocol[] = [
  'shadowsocks',
  'vmess',
  'vless',
  'trojan',
  'tuic',
  'hysteria2',
  'anytls',
]
const networks: V2NodeNetwork[] = ['tcp', 'ws', 'grpc', 'http', 'httpupgrade', 'xhttp']
const jsonFields = [
  'tls_settings',
  'network_settings',
  'encryption_settings',
  'padding_scheme',
] as const

type JsonField = (typeof jsonFields)[number]
type NodeFormValues = Partial<Omit<V2Node, JsonField | 'group_id'>> & {
  group_id?: Array<number | string>
  tls_settings?: string
  network_settings?: string
  encryption_settings?: string
  padding_scheme?: string
}

function jsonText(value: unknown): string {
  if (value == null) return ''
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function nodePayload(values: NodeFormValues): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    ...values,
    group_id: (values.group_id || []).map((value) => Number(value)),
    disable_sni: values.disable_sni ? 1 : 0,
    zero_rtt_handshake: values.zero_rtt_handshake ? 1 : 0,
    show: values.show ? 1 : 0,
  }
  for (const field of jsonFields) {
    const raw = values[field]
    if (typeof raw !== 'string' || !raw.trim()) {
      delete payload[field]
      continue
    }
    try {
      payload[field] = JSON.parse(raw)
    } catch {
      throw new Error(`${field} 不是有效的 JSON`)
    }
  }
  for (const [key, value] of Object.entries(payload)) {
    if (value === '' || value === undefined || value === null) delete payload[key]
  }
  if (values.protocol === 'hysteria2' || values.protocol === 'tuic') {
    delete payload.network
    delete payload.network_settings
  }
  return payload
}

function HealthReport({ health }: { health?: V2NodeConfigHealth | null }) {
  if (!health || health.ok) {
    return <Alert type="success" showIcon message="配置体检通过" description="未发现与 v2node 协议定义冲突的字段。" />
  }
  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      {health.issues.map((issue, index) => (
        <Alert
          key={`${issue.code}:${issue.field}:${index}`}
          type={issue.severity === 'error' ? 'error' : 'warning'}
          showIcon
          message={`${issue.field}：${issue.message}`}
          description={`修改建议：${issue.fix}`}
        />
      ))}
    </Space>
  )
}

export default function NodesPage() {
  const [form] = Form.useForm<NodeFormValues>()
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [acting, setActing] = useState<string | null>(null)
  const [editing, setEditing] = useState<V2Node | null>(null)
  const [modalOpen, setModalOpen] = useState(false)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchResult, setBatchResult] = useState<V2NodeBatchDeleteResult | null>(null)
  const [selectedPresetKey, setSelectedPresetKey] = useState<string>()
  const [healthNode, setHealthNode] = useState<V2Node | null>(null)
  const [sniEntries, setSniEntries] = useState<SniEntry[]>([])
  const [sniLoading, setSniLoading] = useState(false)
  const [selectedSniId, setSelectedSniId] = useState<number>()
  const [manualSni, setManualSni] = useState(false)
  const [creationUnresolved, setCreationUnresolved] = useState(false)
  const selectedProtocol = Form.useWatch('protocol', form)
  const selectedTls = Form.useWatch('tls', form)
  const tlsText = Form.useWatch('tls_settings', form)
  const reality = selectedProtocol === 'vless' && Number(selectedTls) === 2
  let tlsValues: Record<string, unknown> = {}
  try { tlsValues = JSON.parse(tlsText || '{}') || {} } catch { /* Form save validates JSON. */ }

  const loadSni = async (node?: V2Node) => {
    setSniLoading(true)
    try {
      const res = await api.get<SniEntry[]>('/sni')
      setSniEntries(res.data)
      if (node) {
        const bound = res.data.find((entry) => entry.qualified && entry.bound_node_type === 'v2node' &&
          entry.bound_node_id === node.id && node.tls_settings?.dest === entry.domain &&
          node.tls_settings?.server_name === entry.domain)
        setSelectedSniId(bound?.id)
      }
    } catch (err) {
      message.error(getErrorMessage(err, '读取 SNI 库失败'))
    } finally { setSniLoading(false) }
  }

  const chooseSni = (id?: number) => {
    setSelectedSniId(id)
    const entry = sniEntries.find((item) => item.id === id)
    if (!entry) return
    try {
      const tls = JSON.parse(form.getFieldValue('tls_settings') || '{}')
      if (!tls || typeof tls !== 'object' || Array.isArray(tls)) throw new Error()
      form.setFieldValue('tls_settings', JSON.stringify(fillSni(tls, entry), null, 2))
    } catch {
      setSelectedSniId(undefined)
      message.error('请先修正 TLS Settings JSON，再选择 SNI')
    }
  }

  const selectedPreset = nodePresets.find((preset) => preset.key === selectedPresetKey)

  const load = async () => {
    setLoading(true)
    try {
      const res = await api.get<{ nodes: V2Node[] }>('/integrations/xiaov2board/nodes')
      setNodes((res.data.nodes || []).filter((node) => node.type === 'v2node'))
    } catch (err) {
      message.error(getErrorMessage(err, '读取 v2node 节点失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const openCreate = () => {
    setSelectedSniId(undefined)
    setManualSni(false)
    setCreationUnresolved(false)
    void loadSni()
    setEditing(null)
    setSelectedPresetKey(undefined)
    form.resetFields()
    form.setFieldsValue({
      group_id: [1],
      port: 443,
      server_port: 443,
      protocol: 'vless',
      tls: 0,
      network: 'tcp',
      disable_sni: 0,
      zero_rtt_handshake: 0,
      rate: 1,
      show: 1,
      sort: 0,
    })
    setModalOpen(true)
  }

  const openEdit = (node: V2Node) => {
    setSelectedSniId(undefined)
    setManualSni(false)
    setCreationUnresolved(false)
    void loadSni(node)
    setEditing(node)
    setSelectedPresetKey(undefined)
    form.resetFields()
    form.setFieldsValue({
      ...node,
      trusted_x_forwarded_for: node.trusted_x_forwarded_for || undefined,
      tags: node.tags || undefined,
      disable_sni: node.disable_sni ? 1 : 0,
      zero_rtt_handshake: node.zero_rtt_handshake ? 1 : 0,
      show: node.show ?? (node.enabled ? 1 : 0),
      tls_settings: jsonText(node.tls_settings),
      network_settings: jsonText(node.network_settings),
      encryption_settings: jsonText(node.encryption_settings),
      padding_scheme: jsonText(node.padding_scheme),
    })
    setModalOpen(true)
  }

  const applyPreset = (key?: string) => {
    setSelectedSniId(undefined)
    setSelectedPresetKey(key)
    const preset = nodePresets.find((item) => item.key === key)
    if (preset) form.setFieldsValue(preset.fields)
  }

  const protocolChanged = (protocol: V2NodeProtocol) => {
    if (protocol === 'hysteria2' || protocol === 'tuic') {
      form.setFieldsValue({ network: undefined, network_settings: '' })
    } else if (!form.getFieldValue('network')) {
      form.setFieldValue('network', 'tcp')
    }
  }

  const save = async (values: NodeFormValues) => {
    if (creationUnresolved) {
      message.error('新节点已创建但 ID 未确认，请关闭窗口并刷新列表后编辑')
      return
    }
    setSaving(true)
    try {
      const payload = nodePayload(values)
      const entry = reality && !manualSni ? sniEntries.find((item) => item.id === selectedSniId) : undefined
      if (reality && !manualSni && selectedSniId !== undefined && !entry) {
        throw new Error('所选 SNI 已不在库中，请重新选择')
      }
      await saveNodeWithSni(api, payload, editing?.id, entry, (node) => {
        setCreationUnresolved(node === null)
        if (node) setEditing(node)
      })
      message.success(entry ? 'v2node 已保存，SNI 库绑定已建立' : 'v2node 已保存')
      setModalOpen(false)
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, err instanceof Error ? err.message : '保存节点失败'))
    } finally {
      setSaving(false)
    }
  }

  const copyNode = async (node: V2Node) => {
    setActing(`copy:${node.id}`)
    try {
      await api.post(`/integrations/xiaov2board/v2nodes/${node.id}/copy`)
      message.success(`已复制 ${node.name}，副本默认停用`)
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '复制节点失败'))
    } finally {
      setActing(null)
    }
  }

  const deleteNode = async (node: V2Node) => {
    setActing(`delete:${node.id}`)
    try {
      await api.delete(`/integrations/xiaov2board/v2nodes/${node.id}`)
      message.success(`已删除 ${node.name}`)
      setSelectedIds((ids) => ids.filter((id) => id !== node.id))
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '删除节点失败'))
    } finally {
      setActing(null)
    }
  }

  const batchDelete = async () => {
    if (!selectedIds.length) return
    setActing('batch-delete')
    setBatchResult(null)
    try {
      const res = await api.post<V2NodeBatchDeleteResult>(
        '/integrations/xiaov2board/v2nodes/batch-delete',
        { ids: selectedIds },
      )
      setBatchResult(res.data)
      setSelectedIds(res.data.failed.map((item) => item.id))
      if (res.data.failed.length) {
        message.warning(res.data.message)
      } else {
        message.success(res.data.message)
      }
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '批量删除请求失败'))
    } finally {
      setActing(null)
    }
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <Typography.Title level={3} style={{ margin: 0 }}>
            节点管理
          </Typography.Title>
          <Typography.Text type="secondary">仅管理统一表中的 v2node，不操作旧协议节点表。</Typography.Text>
        </div>
        <Space wrap>
          <Button onClick={() => void load()} loading={loading}>刷新</Button>
          <Button type="primary" onClick={openCreate}>新增 v2node</Button>
        </Space>
      </div>

      {batchResult && (
        <Alert
          closable
          onClose={() => setBatchResult(null)}
          type={batchResult.failed.length ? 'warning' : 'success'}
          showIcon
          message={batchResult.message}
          description={
            <Space direction="vertical" size={2}>
              {batchResult.succeeded.length > 0 && (
                <span>成功：{batchResult.succeeded.map((id) => `#${id}`).join('、')}</span>
              )}
              {batchResult.failed.map((item) => {
                const node = nodes.find((candidate) => candidate.id === item.id)
                return <span key={item.id}>失败：{node?.name || 'v2node'} #{item.id} — {item.error}</span>
              })}
            </Space>
          }
        />
      )}

      <Card>
        <Space style={{ marginBottom: 16 }} wrap>
          <Typography.Text>已选择 {selectedIds.length} 个节点</Typography.Text>
          <Popconfirm
            title={`确认删除选中的 ${selectedIds.length} 个 v2node？`}
            description="会逐个执行，成功项不会因其他节点失败而回滚。"
            disabled={!selectedIds.length}
            onConfirm={() => void batchDelete()}
          >
            <Button danger disabled={!selectedIds.length} loading={acting === 'batch-delete'}>
              批量删除
            </Button>
          </Popconfirm>
        </Space>
        <Table<V2Node>
          rowKey="id"
          loading={loading}
          dataSource={nodes}
          rowSelection={{
            selectedRowKeys: selectedIds,
            onChange: (keys) => setSelectedIds(keys.map(Number)),
          }}
          pagination={{ pageSize: 20, showSizeChanger: true }}
          scroll={{ x: 1050 }}
          locale={{ emptyText: '暂无 v2node，请先确认面板联动配置可用' }}
          columns={[
            { title: '名称', dataIndex: 'name', fixed: 'left', width: 170 },
            { title: '协议', dataIndex: 'protocol', width: 110 },
            {
              title: '客户端地址',
              width: 220,
              render: (_, node) => `${node.host}:${node.port}`,
            },
            { title: '后端端口', dataIndex: 'server_port', width: 100 },
            { title: 'TLS', dataIndex: 'tls', width: 70 },
            {
              title: '传输',
              dataIndex: 'network',
              width: 100,
              render: (value, node) =>
                ['hysteria2', 'tuic'].includes(node.protocol) ? '协议内置' : value || '-',
            },
            {
              title: '配置体检',
              width: 120,
              render: (_, node) => (
                <Button type="link" size="small" onClick={() => setHealthNode(node)}>
                  <Tag color={node.config_health?.ok ? 'green' : 'orange'}>
                    {node.config_health?.ok
                      ? '通过'
                      : `${node.config_health?.issues.length || 0} 项问题`}
                  </Tag>
                </Button>
              ),
            },
            {
              title: '状态',
              width: 90,
              render: (_, node) => (
                <Tag color={Number(node.available_status || 0) > 0 ? 'green' : 'default'}>
                  {Number(node.available_status || 0) > 0 ? '在线' : '离线'}
                </Tag>
              ),
            },
            {
              title: '操作',
              fixed: 'right',
              width: 190,
              render: (_, node) => (
                <Space size="small">
                  <Button type="link" size="small" onClick={() => openEdit(node)}>编辑</Button>
                  <Button
                    type="link"
                    size="small"
                    loading={acting === `copy:${node.id}`}
                    onClick={() => void copyNode(node)}
                  >
                    复制
                  </Button>
                  <Popconfirm title={`确认删除 ${node.name}？`} onConfirm={() => void deleteNode(node)}>
                    <Button
                      danger
                      type="link"
                      size="small"
                      loading={acting === `delete:${node.id}`}
                    >
                      删除
                    </Button>
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title={editing ? `编辑 v2node #${editing.id}` : '新增 v2node'}
        open={modalOpen}
        width={1000}
        confirmLoading={saving}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        okText="保存"
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="Reality、后量子和 ECH 密钥由面板生成"
          description="本工具不会生成、保存或提交 private/public key、ech_key、ech_config 等密钥字段。"
        />
        <Form<NodeFormValues> form={form} layout="vertical" onFinish={(values) => void save(values)}>
          <Form.Item label="从预设开始">
            <Select
              allowClear
              value={selectedPresetKey}
              placeholder="选择一个预设填充表单，所有字段仍可修改"
              options={nodePresets.map((preset) => ({
                value: preset.key,
                label: `${preset.label}${preset.autoDeployable ? ' · 支持自动部署' : ''}`,
              }))}
              onChange={applyPreset}
            />
          </Form.Item>
          {selectedPreset && (
            <Alert
              showIcon
              type={selectedPreset.autoDeployable ? 'info' : 'warning'}
              style={{ marginBottom: 16 }}
              message={selectedPreset.label}
              description={
                <Space direction="vertical" size={2}>
                  <span>{selectedPreset.description}</span>
                  <span>注意：{selectedPreset.caveat}</span>
                  {!selectedPreset.autoDeployable && (
                    <Typography.Text strong>
                      此模板不支持开机自动部署，新实例需自行安装服务端
                    </Typography.Text>
                  )}
                </Space>
              }
            />
          )}
          <Row gutter={16}>
            <Col xs={24} md={8}>
              <Form.Item name="group_id" label="用户组 ID" rules={[{ required: true, message: '至少填写一个用户组 ID' }]}>
                <Select mode="tags" tokenSeparators={[',']} placeholder="例如 1, 2" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="name" label="节点名称" rules={[{ required: true }]}>
                <Input />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="host" label="客户端 Host" rules={[{ required: true }]}>
                <Input />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="port" label="客户端端口 port" rules={[{ required: true }]}>
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="server_port" label="后端端口 server_port" rules={[{ required: true }]}>
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="protocol" label="协议" rules={[{ required: true }]}>
                <Select
                  options={protocols.map((value) => ({ value, label: value }))}
                  onChange={protocolChanged}
                />
              </Form.Item>
            </Col>
            {!['hysteria2', 'tuic'].includes(String(selectedProtocol || '')) ? (
              <Col xs={24} md={6}>
                <Form.Item name="network" label="传输方式" rules={[{ required: true }]}>
                  <Select options={networks.map((value) => ({ value, label: value }))} />
                </Form.Item>
              </Col>
            ) : (
              <Col xs={24} md={6}>
                <Alert
                  type="info"
                  showIcon
                  message="该协议没有传输方式字段"
                  description="Hysteria2/TUIC 使用协议内置的 QUIC 传输。"
                />
              </Col>
            )}
            <Col xs={24} md={6}>
              <Form.Item name="tls" label="TLS" rules={[{ required: true }]}>
                <Select options={[{ value: 0, label: '0 — 关闭' }, { value: 1, label: '1 — TLS' }, { value: 2, label: '2 — Reality' }]} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="rate" label="倍率 rate" rules={[{ required: true }]}>
                <InputNumber min={0} step={0.1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={12} md={6}>
              <Form.Item name="disable_sni" label="禁用 SNI" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={12} md={6}>
              <Form.Item name="zero_rtt_handshake" label="0-RTT" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>

          {reality && (
            <Card size="small" title="REALITY 伪装目标" style={{ marginBottom: 16 }}>
              <Space style={{ marginBottom: 12 }}>
                <Switch checked={manualSni} onChange={(manual) => {
                  setManualSni(manual)
                  setSelectedSniId(undefined)
                }} />
                <span>手工输入</span>
                <Button size="small" loading={sniLoading} onClick={() => void loadSni()}>刷新 SNI 库</Button>
              </Space>
              {!manualSni ? (
                <Row gutter={16}>
                  {(['dest', 'server_name'] as const).map((field) => (
                    <Col span={12} key={field}>
                      <Form.Item label={field} extra={`当前值：${String(tlsValues[field] || '未设置')}`}>
                        <Select
                          showSearch allowClear loading={sniLoading}
                          value={selectedSniId} optionFilterProp="label"
                          placeholder="选择合格 SNI，将同时填充两个字段"
                          options={sniOptions(sniEntries, nodes, editing?.id)}
                          onChange={chooseSni}
                        />
                      </Form.Item>
                    </Col>
                  ))}
                </Row>
              ) : (
                <Row gutter={16}>
                  {(['dest', 'server_name'] as const).map((field) => (
                    <Col span={12} key={field}>
                      <Form.Item label={field}>
                        <Input value={String(tlsValues[field] || '')} onChange={(event) => {
                          try {
                            const tls = JSON.parse(form.getFieldValue('tls_settings') || '{}')
                            form.setFieldValue('tls_settings', JSON.stringify({ ...tls, [field]: event.target.value }, null, 2))
                          } catch { message.error('请先修正 TLS Settings JSON') }
                        }} />
                      </Form.Item>
                    </Col>
                  ))}
                </Row>
              )}
              {(manualSni || !selectedSniId) && <Alert type="warning" showIcon message="手工填写的伪装目标未纳入 SNI 库，不受合格性校验与定期复检保护" />}
              <Typography.Text type="secondary">仅列出合格 SNI；其它节点占用的条目不可选。保存后复用 SNI 库绑定规则。</Typography.Text>
            </Card>
          )}

          <Collapse
            items={[
              {
                key: 'advanced',
                label: '高级与协议字段',
                children: (
                  <Row gutter={16}>
                    <Col xs={24} md={6}><Form.Item name="route_id" label="路由 ID"><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
                    <Col xs={24} md={6}><Form.Item name="parent_id" label="父节点 ID"><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
                    <Col xs={24} md={6}><Form.Item name="listen_ip" label="监听 IP"><Input /></Form.Item></Col>
                    <Col xs={24} md={6}><Form.Item name="sort" label="排序"><InputNumber style={{ width: '100%' }} /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="flow" label="Flow"><Input /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="encryption" label="Encryption"><Input placeholder="例如 mlkem768x25519plus" /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="cipher" label="Cipher"><Input /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="udp_relay_mode" label="UDP Relay Mode"><Input /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="congestion_control" label="拥塞控制"><Input /></Form.Item></Col>
                    <Col xs={24} md={4}><Form.Item name="up_mbps" label="上行 Mbps"><InputNumber min={0} style={{ width: '100%' }} /></Form.Item></Col>
                    <Col xs={24} md={4}><Form.Item name="down_mbps" label="下行 Mbps"><InputNumber min={0} style={{ width: '100%' }} /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="obfs" label="Obfs"><Input /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="obfs_password" label="Obfs Password"><Input.Password /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="tags" label="标签"><Select mode="tags" /></Form.Item></Col>
                    <Col xs={24} md={8}><Form.Item name="show" label="订阅中显示" valuePropName="checked"><Switch /></Form.Item></Col>
                    <Col xs={24}>
                      <Collapse
                        ghost
                        size="small"
                        items={[
                          {
                            key: 'reality-camouflage-guide',
                            label: <Typography.Text type="secondary">REALITY dest / server_name 伪装目标怎么选？</Typography.Text>,
                            children: (
                              <Typography.Text type="secondary">
                                <ul style={{ margin: 0, paddingInlineStart: 20 }}>
                                  {sniGuidance.map((item) => <li key={item}>{item}</li>)}
                                </ul>
                              </Typography.Text>
                            ),
                          },
                        ]}
                      />
                    </Col>
                    <Col xs={24}><Form.Item name="tls_settings" label="TLS Settings（JSON）"><Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} /></Form.Item></Col>
                    <Col xs={24}><Form.Item name="network_settings" label="Network Settings（JSON）"><Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} /></Form.Item></Col>
                    <Col xs={24}><Form.Item name="encryption_settings" label="Encryption Settings（JSON）"><Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} /></Form.Item></Col>
                    <Col xs={24}><Form.Item name="padding_scheme" label="Padding Scheme（JSON）"><Input.TextArea autoSize={{ minRows: 2, maxRows: 8 }} /></Form.Item></Col>
                  </Row>
                ),
              },
            ]}
          />
        </Form>
      </Modal>
      <Modal
        title={healthNode ? `配置体检：${healthNode.name} (#${healthNode.id})` : '配置体检'}
        open={Boolean(healthNode)}
        footer={null}
        width={760}
        onCancel={() => setHealthNode(null)}
      >
        <HealthReport health={healthNode?.config_health} />
      </Modal>
    </Space>
  )
}
