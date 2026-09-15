import {
  Alert,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Typography,
  message,
} from 'antd'
import PageHeader, { PageContainer } from '../components/PageHeader'
import { useCallback, useEffect, useMemo, useState } from 'react'
import api, {
  type EntryPoint,
  type ExternalNode,
  getErrorMessage,
  type V2Node,
} from '../api/client'
import StatusDot from '../components/StatusDot'
import { monitorStatusMeta } from '../utils/status'

type PanelNode = V2Node & {
  bound_instance?: { region: string; name: string } | null
}

type ExternalForm = {
  name: string
  region: string
  external_host: string
  note?: string
  monitor_enabled: boolean
  monitor_port: number
  monitor_failure_threshold: number
  xiaov2board_node_id?: number
  active_entry_id?: number
  takeover_bound_node?: boolean
}

function formatTime(value?: string | null) {
  return value ? new Date(value).toLocaleString() : '尚未检测'
}

export default function ExternalNodesPage() {
  const [rows, setRows] = useState<ExternalNode[]>([])
  const [nodes, setNodes] = useState<PanelNode[]>([])
  const [entries, setEntries] = useState<EntryPoint[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<ExternalNode | null>(null)
  const [form] = Form.useForm<ExternalForm>()
  const takeover = Form.useWatch('takeover_bound_node', form) || false

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [externalRes, nodeRes, entryRes] = await Promise.all([
        api.get<ExternalNode[]>('/external-nodes'),
        api.get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes'),
        api.get<EntryPoint[]>('/entries'),
      ])
      setRows(externalRes.data)
      setNodes((nodeRes.data.nodes || []).filter((node) => node.type === 'v2node'))
      setEntries(entryRes.data)
    } catch (err) {
      message.error(getErrorMessage(err, '读取外部节点失败'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const nodeNames = useMemo(
    () => new Map(nodes.map((node) => [node.id, node.name])),
    [nodes],
  )

  function openCreate() {
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({
      monitor_enabled: false,
      monitor_port: 443,
      monitor_failure_threshold: 3,
      takeover_bound_node: false,
    })
    setModalOpen(true)
  }

  function openEdit(row: ExternalNode) {
    setEditing(row)
    form.resetFields()
    form.setFieldsValue({
      name: row.name,
      region: row.region,
      external_host: row.external_host,
      note: row.note || undefined,
      monitor_enabled: row.monitor_enabled,
      monitor_port: row.monitor_port,
      monitor_failure_threshold: row.monitor_failure_threshold,
      xiaov2board_node_id: row.xiaov2board_node_id || undefined,
      active_entry_id: row.active_entry_id || undefined,
      takeover_bound_node: false,
    })
    setModalOpen(true)
  }

  async function save(values: ExternalForm) {
    setSaving(true)
    const payload = {
      ...values,
      xiaov2board_node_type: values.xiaov2board_node_id ? 'v2node' : null,
      xiaov2board_node_id: values.xiaov2board_node_id || null,
      active_entry_id: values.active_entry_id || null,
      auto_change_ip: false,
    }
    try {
      if (editing) {
        await api.patch(`/external-nodes/${editing.id}`, payload)
      } else {
        await api.post('/external-nodes', payload)
      }
      message.success(editing ? '外部节点已更新' : '外部节点已添加')
      setModalOpen(false)
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '保存失败'))
    } finally {
      setSaving(false)
    }
  }

  async function toggleMonitor(row: ExternalNode, enabled: boolean) {
    try {
      await api.patch(`/external-nodes/${row.id}`, { monitor_enabled: enabled })
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '更新定时探测失败'))
    }
  }

  async function remove(row: ExternalNode) {
    try {
      await api.delete(`/external-nodes/${row.id}`)
      message.success('外部节点记录已删除')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '删除失败'))
    }
  }

  const columns = [
    { title: '名称', dataIndex: 'name' },
    { title: '归属标签', dataIndex: 'region' },
    {
      title: '探测地址',
      render: (_: unknown, row: ExternalNode) => (
        <Typography.Text copyable>{row.external_host}:{row.monitor_port}</Typography.Text>
      ),
    },
    {
      title: '绑定的面板节点',
      render: (_: unknown, row: ExternalNode) => row.xiaov2board_node_id
        ? `${nodeNames.get(row.xiaov2board_node_id) || 'v2node'} (#${row.xiaov2board_node_id})`
        : '未绑定',
    },
    {
      title: '监控状态',
      render: (_: unknown, row: ExternalNode) => {
        const meta = monitorStatusMeta[row.monitor_status] || {
          label: row.monitor_status || '未知',
          color: 'default',
        }
        return (
          <Space direction="vertical" size={0}>
            <StatusDot color={meta.color} label={meta.label} />
            {row.monitor_message && <Typography.Text type="secondary">{row.monitor_message}</Typography.Text>}
          </Space>
        )
      },
    },
    { title: '最后检测', render: (_: unknown, row: ExternalNode) => formatTime(row.monitor_last_checked_at) },
    { title: '流量', render: () => <Typography.Text type="secondary">不适用</Typography.Text> },
    {
      title: '定时探测',
      render: (_: unknown, row: ExternalNode) => (
        <Switch checked={row.monitor_enabled} onChange={(value) => void toggleMonitor(row, value)} />
      ),
    },
    {
      title: '操作',
      render: (_: unknown, row: ExternalNode) => (
        <Space>
          <Button size="small" onClick={() => openEdit(row)}>编辑</Button>
          <Popconfirm
            title="只删除 NodeKeeper 记录，不会删除面板节点或云资源。确定继续？"
            onConfirm={() => void remove(row)}
          >
            <Button size="small" danger>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <PageContainer>
      <PageHeader
        title="外部节点"
        subtitle="非 AWS 或不由本平台开通的节点，纳入探测、告警与入口池切换。"
        extra={<Button type="primary" onClick={openCreate}>添加外部节点</Button>}
      />
      <Alert
        type="info"
        showIcon
        message="外部节点只做监控、告警和入口池切换，不支持换 IP、换机、开关机或 AWS 流量统计。"
      />
      <Card title="只监控节点">
        <Table rowKey="id" dataSource={rows} columns={columns} loading={loading} scroll={{ x: 1250 }} />
      </Card>

      <Modal
        title={editing ? '编辑外部节点' : '添加外部节点'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={saving}
        width={680}
      >
        <Form form={form} layout="vertical" onFinish={(values) => void save(values)}>
          <Space align="start" style={{ width: '100%' }} size="large">
            <Form.Item name="name" label="名称" rules={[{ required: true, message: '请输入名称' }]}>
              <Input style={{ width: 260 }} />
            </Form.Item>
            <Form.Item name="region" label="归属标签" rules={[{ required: true, message: '请输入归属标签' }]}>
              <Input style={{ width: 260 }} placeholder="例如云厂商和地区标签" />
            </Form.Item>
          </Space>
          <Space align="start" style={{ width: '100%' }} size="large">
            <Form.Item name="external_host" label="探测地址" rules={[{ required: true, message: '请输入 IP 或域名' }]}>
              <Input style={{ width: 360 }} placeholder="IP 或域名，不带协议和端口" />
            </Form.Item>
            <Form.Item name="monitor_port" label="探测端口" rules={[{ required: true }]}>
              <InputNumber min={1} max={65535} />
            </Form.Item>
          </Space>
          <Form.Item name="xiaov2board_node_id" label="绑定的 v2node 面板节点">
            <Select
              allowClear
              placeholder="可选；用于面板心跳双信号判断"
              options={nodes.map((node) => {
                const occupied = Boolean(
                  node.bound_instance && node.id !== editing?.xiaov2board_node_id
                )
                return {
                  value: node.id,
                  label: occupied
                    ? `${node.name}（已绑定 ${node.bound_instance?.region}/${node.bound_instance?.name}）`
                    : `${node.name} (#${node.id})`,
                  disabled: occupied && !takeover,
                }
              })}
            />
          </Form.Item>
          <Form.Item name="takeover_bound_node" valuePropName="checked">
            <Checkbox>允许从原实例或外部节点接管已占用的面板节点</Checkbox>
          </Form.Item>
          <Form.Item name="active_entry_id" label="当前入口池入口">
            <Select
              allowClear
              placeholder="可选；设置后探测失败可秒切到其它健康入口"
              options={entries.map((entry) => ({
                value: entry.id,
                label: `${entry.name}（${entry.host}:${entry.service_port}）`,
              }))}
            />
          </Form.Item>
          <Space align="start" size="large">
            <Form.Item name="monitor_enabled" label="定时探测" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="monitor_failure_threshold" label="连续失败阈值">
              <InputNumber min={2} max={10} />
            </Form.Item>
          </Space>
          <Form.Item name="note" label="备注"><Input /></Form.Item>
        </Form>
      </Modal>
    </PageContainer>
  )
}
