import {
  Alert,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import { useCallback, useEffect, useMemo, useState } from 'react'
import api, { getErrorMessage, type SniEntry, type V2Node } from '../api/client'
import StatusDot from '../components/StatusDot'
import { sniGuidance } from '../utils/sniGuidance'

function checkDot(value: boolean | null, positiveLabel: string, negativeLabel: string) {
  if (value == null) return <StatusDot color="default" label="未验证" />
  return <StatusDot color={value ? 'green' : 'red'} label={value ? positiveLabel : negativeLabel} />
}

function qualification(entry: SniEntry) {
  if (entry.qualification_status === 'qualified') return <Tag color="success">合格可用</Tag>
  if (entry.qualification_status === 'cn_unverified') return <Tag color="warning">大陆可达性未验证</Tag>
  if (entry.qualification_status === 'unverified') return <Tag>未验证</Tag>
  return <Tag color="error">不合格</Tag>
}

function formatTime(value?: string | null) {
  return value ? new Date(value).toLocaleString() : '未验证'
}

export default function SniPage() {
  const [entries, setEntries] = useState<SniEntry[]>([])
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [loading, setLoading] = useState(false)
  const [checkingId, setCheckingId] = useState<number | null>(null)
  const [addOpen, setAddOpen] = useState(false)
  const [bindOpen, setBindOpen] = useState(false)
  const [addForm] = Form.useForm()
  const [bindForm] = Form.useForm()
  const takeover = Form.useWatch('takeover', bindForm) || false

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [entryRes, nodeRes] = await Promise.all([
        api.get<SniEntry[]>('/sni'),
        api.get<{ nodes: V2Node[] }>('/integrations/xiaov2board/nodes'),
      ])
      setEntries(entryRes.data)
      setNodes((nodeRes.data.nodes || []).filter((node) => node.protocol === 'vless' && Number(node.tls) === 2))
    } catch (err) {
      message.error(getErrorMessage(err, '读取 SNI 库失败'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const nodeNames = useMemo(
    () => new Map(nodes.map((node) => [node.id, node.name])),
    [nodes],
  )

  async function addEntry(values: { domain: string; note?: string }) {
    try {
      await api.post('/sni', values)
      message.success('已添加；请手动触发校验并标记大陆可达性')
      setAddOpen(false)
      addForm.resetFields()
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '添加失败'))
    }
  }

  async function checkEntry(id: number) {
    setCheckingId(id)
    try {
      await api.post(`/sni/${id}/check`)
      message.success('校验完成')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '校验失败'))
    } finally {
      setCheckingId(null)
    }
  }

  async function setCnReachability(id: number, value: 'unknown' | 'reachable' | 'blocked') {
    try {
      await api.patch(`/sni/${id}/cn-reachable`, {
        cn_reachable: value === 'unknown' ? null : value === 'reachable',
      })
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '更新失败'))
    }
  }

  async function deleteEntry(id: number) {
    try {
      await api.delete(`/sni/${id}`)
      message.success('已删除')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '删除失败'))
    }
  }

  async function bindEntry(values: { node_id: number; entry_id: number; takeover?: boolean }) {
    try {
      await api.post(`/sni/${values.entry_id}/bind`, {
        node_id: values.node_id,
        node_type: 'v2node',
        takeover: Boolean(values.takeover),
      })
      message.success('面板节点与本地绑定已同步更新')
      setBindOpen(false)
      bindForm.resetFields()
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '更换 SNI 失败'))
    }
  }

  const columns = [
    {
      title: '域名',
      dataIndex: 'domain',
      render: (domain: string, row: SniEntry) => (
        <Space direction="vertical" size={0}>
          <Typography.Text copyable>{domain}</Typography.Text>
          {qualification(row)}
          {row.note && <Typography.Text type="secondary">{row.note}</Typography.Text>}
        </Space>
      ),
    },
    { title: 'TLS 1.3', render: (_: unknown, row: SniEntry) => checkDot(row.tls13_ok, '通过', '不支持') },
    { title: 'HTTP/2', render: (_: unknown, row: SniEntry) => checkDot(row.http2_ok, '通过', '不支持') },
    {
      title: '跳转',
      render: (_: unknown, row: SniEntry) => row.is_redirect == null
        ? <StatusDot color="default" label="未验证" />
        : <StatusDot color={row.is_redirect ? 'red' : 'green'} label={row.is_redirect ? '跨域跳转' : '无跨域跳转'} />,
    },
    { title: 'OCSP', render: (_: unknown, row: SniEntry) => checkDot(row.ocsp_stapling, '有装订', '无装订') },
    {
      title: '证书有效期',
      render: (_: unknown, row: SniEntry) => row.cert_expires_at
        ? <StatusDot
            color={new Date(row.cert_expires_at).getTime() > Date.now() ? 'green' : 'red'}
            label={new Date(row.cert_expires_at).toLocaleDateString()}
          />
        : <StatusDot color="default" label="未验证" />,
    },
    {
      title: '本机可达',
      render: (_: unknown, row: SniEntry) => (
        <Space direction="vertical" size={0}>
          {checkDot(row.reachable_from_host, '可达', '不可达')}
          {row.latency_ms != null && <Typography.Text type="secondary">{Math.round(row.latency_ms)} ms</Typography.Text>}
        </Space>
      ),
    },
    {
      title: '大陆可达性',
      render: (_: unknown, row: SniEntry) => (
        <Select
          size="small"
          value={row.cn_reachable == null ? 'unknown' : row.cn_reachable ? 'reachable' : 'blocked'}
          style={{ width: 110 }}
          onChange={(value) => void setCnReachability(row.id, value)}
          options={[
            { value: 'unknown', label: '未验证' },
            { value: 'reachable', label: '可访问' },
            { value: 'blocked', label: '不可访问' },
          ]}
        />
      ),
    },
    {
      title: '绑定节点',
      render: (_: unknown, row: SniEntry) => row.bound_node_id
        ? `${nodeNames.get(row.bound_node_id) || '节点'} (#${row.bound_node_id})`
        : '未绑定',
    },
    { title: '最后校验', render: (_: unknown, row: SniEntry) => formatTime(row.last_checked_at) },
    {
      title: '操作',
      render: (_: unknown, row: SniEntry) => (
        <Space>
          <Button size="small" loading={checkingId === row.id} onClick={() => void checkEntry(row.id)}>校验</Button>
          <Popconfirm title="确定从库中删除？面板节点配置不会自动改写。" onConfirm={() => void deleteEntry(row.id)}>
            <Button size="small" danger disabled={row.bound_node_id != null}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <Typography.Title level={2} style={{ margin: 0 }}>SNI 库</Typography.Title>
      <Alert
        type="info"
        showIcon
        message="REALITY dest / serverNames 伪装目标选择标准"
        description={<ul style={{ marginBottom: 0 }}>{sniGuidance.map((item) => <li key={item}>{item}</li>)}</ul>}
      />
      <Alert
        type="warning"
        showIcon
        message="程序不会生成候选域名，也不会自动判断大陆可达性；只有自动项全通过且人工标记为可访问时，才显示为合格可用。"
      />
      <Card
        title="用户维护的域名"
        extra={
          <Space>
            <Button onClick={() => setBindOpen(true)}>给节点更换 SNI</Button>
            <Button type="primary" onClick={() => setAddOpen(true)}>添加域名</Button>
          </Space>
        }
      >
        <Table rowKey="id" loading={loading} dataSource={entries} columns={columns} scroll={{ x: 1350 }} />
      </Card>

      <Modal title="添加 SNI" open={addOpen} onCancel={() => setAddOpen(false)} onOk={() => addForm.submit()}>
        <Form form={addForm} layout="vertical" onFinish={(values) => void addEntry(values)}>
          <Form.Item name="domain" label="域名" rules={[{ required: true, message: '请输入域名' }]}>
            <Input placeholder="只填写域名，不要带协议、端口或路径" />
          </Form.Item>
          <Form.Item name="note" label="备注"><Input /></Form.Item>
        </Form>
      </Modal>

      <Modal title="给 REALITY 节点更换 SNI" open={bindOpen} onCancel={() => setBindOpen(false)} onOk={() => bindForm.submit()}>
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="面板同步成功后才会更新本地绑定。接管会释放原节点的库内绑定，请明确确认。"
        />
        <Form form={bindForm} layout="vertical" initialValues={{ takeover: false }} onFinish={(values) => void bindEntry(values)}>
          <Form.Item name="node_id" label="目标节点" rules={[{ required: true, message: '请选择目标节点' }]}>
            <Select options={nodes.map((node) => ({ value: node.id, label: `${node.name} (#${node.id})` }))} />
          </Form.Item>
          <Form.Item name="entry_id" label="SNI" rules={[{ required: true, message: '请选择 SNI' }]}>
            <Select
              options={entries.map((entry) => ({
                value: entry.id,
                label: entry.bound_node_id ? `${entry.domain}（已绑定 #${entry.bound_node_id}）` : entry.domain,
                disabled: !entry.qualified || Boolean(entry.bound_node_id && !takeover),
              }))}
            />
          </Form.Item>
          <Form.Item name="takeover" valuePropName="checked">
            <Checkbox>允许从原节点接管已占用的 SNI</Checkbox>
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  )
}
