import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd'
import PageHeader, { FORM_MAX_WIDTH, PageContainer } from '../components/PageHeader'
import { useEffect, useState } from 'react'
import api, { getErrorMessage } from '../api/client'
import StartupTemplateTab from '../components/StartupTemplateTab'

interface PanelConfig {
  configured: boolean
  enabled: boolean
  base_url: string
  admin_path: string
  email: string
  password_set: boolean
  server_token_set: boolean
  verify_ssl: boolean
  orphan_exclude_tags: string
  source: 'database' | 'environment' | 'none'
  updated_at?: string | null
}

interface PanelNode {
  id: number
  type: string
  name?: string | null
  host?: string | null
  available_status?: number | null
  last_check_at?: number | string | null
  upload_bytes?: number
  download_bytes?: number
  traffic_bytes?: number
  enabled?: boolean
}

interface NotificationConfig {
  configured: boolean
  enabled: boolean
  provider: 'generic' | 'telegram' | 'bark' | 'wecom'
  webhook_url_set: boolean
  updated_at?: string | null
}

interface DnsmgrConfig {
  configured: boolean
  enabled: boolean
  base_url: string
  uid?: number | null
  apikey_set: boolean
  updated_at?: string | null
}

export default function IntegrationsPage() {
  const [form] = Form.useForm()
  const [config, setConfig] = useState<PanelConfig | null>(null)
  const [nodes, setNodes] = useState<PanelNode[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [notificationForm] = Form.useForm()
  const [notificationConfig, setNotificationConfig] = useState<NotificationConfig | null>(null)
  const [savingNotification, setSavingNotification] = useState(false)
  const [testingNotification, setTestingNotification] = useState(false)
  const [dnsmgrForm] = Form.useForm()
  const [dnsmgrConfig, setDnsmgrConfig] = useState<DnsmgrConfig | null>(null)
  const [savingDnsmgr, setSavingDnsmgr] = useState(false)
  const [testingDnsmgr, setTestingDnsmgr] = useState(false)
  const [nodeAction, setNodeAction] = useState<string | null>(null)

  const applyConfig = (next: PanelConfig) => {
    setConfig(next)
    form.setFieldsValue({
      enabled: next.enabled,
      base_url: next.base_url,
      admin_path: next.admin_path,
      email: next.email,
      password: '',
      server_token: '',
      verify_ssl: next.verify_ssl,
      orphan_exclude_tags: next.orphan_exclude_tags,
    })
  }

  const load = async () => {
    setLoading(true)
    try {
      const [panelRes, notificationRes, dnsmgrRes] = await Promise.all([
        api.get<PanelConfig>('/integrations/xiaov2board/config'),
        api.get<NotificationConfig>('/integrations/notifications/config'),
        api.get<DnsmgrConfig>('/integrations/dnsmgr/config'),
      ])
      applyConfig(panelRes.data)
      if (panelRes.data.configured) {
        void api
          .get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes')
          .then((res) => setNodes(res.data.nodes || []))
          .catch(() => setNodes([]))
      }
      setNotificationConfig(notificationRes.data)
      notificationForm.setFieldsValue({
        enabled: notificationRes.data.enabled,
        provider: notificationRes.data.provider,
        webhook_url: '',
      })
      setDnsmgrConfig(dnsmgrRes.data)
      dnsmgrForm.setFieldsValue({
        enabled: dnsmgrRes.data.enabled,
        base_url: dnsmgrRes.data.base_url,
        uid: dnsmgrRes.data.uid,
        apikey: '',
      })
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const save = async (values: Record<string, unknown>, notify = true) => {
    const payload = { ...values }
    if (!payload.password) delete payload.password
    if (!payload.server_token) delete payload.server_token
    const res = await api.put<PanelConfig>('/integrations/xiaov2board/config', payload)
    applyConfig(res.data)
    if (notify) message.success('面板配置已加密保存')
    return res.data
  }

  const testConnection = async () => {
    setTesting(true)
    try {
      const values = await form.validateFields()
      const saved = await save(values, false)
      if (!saved.enabled) {
        message.warning('配置已保存，但当前处于停用状态')
        return
      }
      const res = await api.post<{ message: string; nodes: PanelNode[] }>(
        '/integrations/xiaov2board/test',
      )
      setNodes(res.data.nodes || [])
      message.success(res.data.message)
    } catch (err) {
      message.error(getErrorMessage(err, '连接测试失败'))
    } finally {
      setTesting(false)
    }
  }

  const saveNotification = async (values: Record<string, unknown>, notify = true) => {
    const payload = { ...values }
    if (!payload.webhook_url) delete payload.webhook_url
    const res = await api.put<NotificationConfig>('/integrations/notifications/config', payload)
    setNotificationConfig(res.data)
    notificationForm.setFieldValue('webhook_url', '')
    if (notify) message.success('通知配置已加密保存')
    return res.data
  }

  const testNotification = async () => {
    setTestingNotification(true)
    try {
      const values = await notificationForm.validateFields()
      const saved = await saveNotification(values, false)
      if (!saved.enabled) {
        message.warning('配置已保存，但通知当前处于停用状态')
        return
      }
      const res = await api.post<{ message: string }>('/integrations/notifications/test')
      message.success(res.data.message)
    } catch (err) {
      message.error(getErrorMessage(err, '测试通知失败'))
    } finally {
      setTestingNotification(false)
    }
  }

  const saveDnsmgr = async (values: Record<string, unknown>, notify = true) => {
    const payload = { ...values }
    if (!payload.apikey) delete payload.apikey
    const res = await api.put<DnsmgrConfig>('/integrations/dnsmgr/config', payload)
    setDnsmgrConfig(res.data)
    dnsmgrForm.setFieldValue('apikey', '')
    if (notify) message.success('dnsmgr 配置已加密保存')
    return res.data
  }

  const testDnsmgr = async () => {
    setTestingDnsmgr(true)
    try {
      const values = await dnsmgrForm.validateFields()
      const saved = await saveDnsmgr(values, false)
      if (!saved.enabled) {
        message.warning('配置已保存，但 dnsmgr 当前处于停用状态')
        return
      }
      const res = await api.post<{ message: string }>('/integrations/dnsmgr/test')
      message.success(res.data.message)
    } catch (err) {
      message.error(getErrorMessage(err, 'dnsmgr 连接测试失败'))
    } finally {
      setTestingDnsmgr(false)
    }
  }

  const manageNode = async (node: PanelNode, action: 'enable' | 'disable' | 'delete') => {
    const key = `${node.type}:${node.id}:${action}`
    setNodeAction(key)
    try {
      const res = await api.post<{ message: string }>(
        `/integrations/xiaov2board/nodes/${node.type}/${node.id}/${action}`,
      )
      message.success(res.data.message)
      const nodesRes = await api.get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes')
      setNodes(nodesRes.data.nodes || [])
    } catch (err) {
      message.error(getErrorMessage(err, '节点操作失败'))
    } finally {
      setNodeAction(null)
    }
  }

  return (
    <PageContainer>
      <PageHeader
        title="面板与集成"
        subtitle="Xiaov2board 面板连接、dnsmgr DNS 执行器、开机脚本模板与事件通知。"
        tags={<>
          <Tag color={config?.configured ? 'green' : 'default'}>
            {config?.configured ? '面板已配置' : '面板未配置'}
          </Tag>
          {config?.source === 'environment' ? <Tag color="blue">来自环境变量</Tag> : null}
          {config?.source === 'database' ? <Tag color="purple">面板管理</Tag> : null}
        </>}
      />
      <Tabs
        items={[
          {
            key: 'panel',
            label: 'Xiaov2board 面板',
            children: (
              <Space direction="vertical" size="middle" style={{ width: '100%' }}>
                <Alert
                  type="info"
                  showIcon
                  message="XiaoV2board 联动配置"
                  description="仅管理员可以查看和修改。管理员密码和 Server Token 都使用 ENCRYPTION_KEY 加密保存，读取接口只返回“已设置”状态，不返回明文。Server Token 是部署 v2node agent 使用的全局通讯密钥，与管理员账号密码无关。"
                />
                <Card title="连接设置" loading={loading} style={{ maxWidth: FORM_MAX_WIDTH }}>
                  <Form
                    form={form}
                    layout="vertical"
                    initialValues={{ enabled: true, verify_ssl: true }}
                    onFinish={async (values) => {
                      setSaving(true)
                      try {
                        await save(values)
                      } catch (err) {
                        message.error(getErrorMessage(err, '保存失败'))
                      } finally {
                        setSaving(false)
                      }
                    }}
                  >
                    <Form.Item name="enabled" label="启用面板联动" valuePropName="checked">
                      <Switch checkedChildren="启用" unCheckedChildren="停用" />
                    </Form.Item>
                    <Form.Item
                      name="base_url"
                      label="面板地址"
                      rules={[{ required: true, message: '请输入完整面板地址' }]}
                      extra="例如 https://panel.example.com，不要填写末尾的 /api/v1。"
                    >
                      <Input placeholder="https://panel.example.com" autoComplete="off" />
                    </Form.Item>
                    <Form.Item
                      name="admin_path"
                      label="管理员路径"
                      rules={[{ required: true, message: '请输入管理员路径' }]}
                      extra="对应 XiaoV2board 后台路径标识，只填写路径名称。"
                    >
                      <Input placeholder="admin" autoComplete="off" />
                    </Form.Item>
                    <Form.Item
                      name="email"
                      label="管理员邮箱"
                      rules={[{ required: true, message: '请输入管理员邮箱' }]}
                    >
                      <Input placeholder="admin@example.com" autoComplete="off" />
                    </Form.Item>
                    <Form.Item
                      name="password"
                      label={config?.password_set ? '管理员密码（已设置）' : '管理员密码'}
                      rules={config?.password_set ? [] : [{ required: true, message: '首次保存必须填写密码' }]}
                      extra={config?.password_set ? '留空表示保留当前密码。' : undefined}
                    >
                      <Input.Password placeholder={config?.password_set ? '留空保留当前密码' : '请输入密码'} autoComplete="new-password" />
                    </Form.Item>
                    <Form.Item
                      name="server_token"
                      label={config?.server_token_set ? 'Server Token（已设置）' : 'Server Token'}
                      extra={
                        config?.server_token_set
                          ? '留空表示保留当前 Token。它来自 v2board 后台全局设置，不是管理员登录密码。'
                          : '填写 v2board 后台全局设置中的 Server Token；自动部署 v2node 前必须配置。'
                      }
                    >
                      <Input.Password
                        placeholder={config?.server_token_set ? '留空保留当前 Token' : '请输入 Server Token'}
                        autoComplete="new-password"
                      />
                    </Form.Item>
                    <Form.Item
                      name="orphan_exclude_tags"
                      label="孤儿节点排除标签"
                      extra="多个标签用逗号分隔。带任一标签的面板节点不参与孤儿检查；留空表示全部参与。标签需在面板中手工添加。"
                    >
                      <Input placeholder="relay" autoComplete="off" />
                    </Form.Item>
                    <Form.Item
                      name="verify_ssl"
                      label="校验 HTTPS 证书"
                      valuePropName="checked"
                      extra="公网正式证书建议开启；内网自签名证书可关闭。"
                    >
                      <Switch />
                    </Form.Item>
                    <Space wrap>
                      <Button type="primary" htmlType="submit" loading={saving}>
                        保存配置
                      </Button>
                      <Button onClick={() => void testConnection()} loading={testing}>
                        保存并测试连接
                      </Button>
                    </Space>
                  </Form>
                </Card>
                <Card title={`可绑定节点${nodes.length ? `（${nodes.length}）` : ''}`}>
                  <Table
                    rowKey={(row) => `${row.type}:${row.id}`}
                    dataSource={nodes}
                    pagination={false}
                    locale={{ emptyText: '保存并测试连接后显示节点' }}
                    columns={[
                      { title: '名称', dataIndex: 'name', render: (value) => value || '-' },
                      { title: '类型', dataIndex: 'type' },
                      { title: '节点 ID', dataIndex: 'id' },
                      { title: 'Host', dataIndex: 'host', render: (value) => value || '-' },
                      {
                        title: '上报流量',
                        dataIndex: 'traffic_bytes',
                        render: (value) => `${(Number(value || 0) / (1024 ** 3)).toFixed(2)} GB`,
                      },
                      {
                        title: '状态',
                        dataIndex: 'available_status',
                        render: (value) =>
                          Number(value || 0) > 0 ? <Tag color="green">在线</Tag> : <Tag>离线</Tag>,
                      },
                      {
                        title: '操作',
                        render: (_, row) => (
                          <Space wrap>
                            <Button
                              size="small"
                              loading={nodeAction === `${row.type}:${row.id}:${row.enabled ? 'disable' : 'enable'}`}
                              onClick={() => void manageNode(row, row.enabled ? 'disable' : 'enable')}
                            >
                              {row.enabled ? '停用' : '启用'}
                            </Button>
                            <Popconfirm
                              title="确认从面板删除此节点？"
                              description="操作不可恢复，请确认节点已不再使用。"
                              onConfirm={() => void manageNode(row, 'delete')}
                            >
                              <Button
                                size="small"
                                danger
                                loading={nodeAction === `${row.type}:${row.id}:delete`}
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
              </Space>
            ),
          },
          {
            key: 'dnsmgr',
            label: 'dnsmgr DNS',
            children: (
              <Card
                title="dnsmgr DNS 执行器"
                loading={loading}
                style={{ maxWidth: FORM_MAX_WIDTH }}
                extra={
                  <Tag color={dnsmgrConfig?.enabled ? 'green' : 'default'}>
                    {dnsmgrConfig?.enabled ? '已启用' : '未启用'}
                  </Tag>
                }
              >
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 16 }}
                  message="只执行本系统下达的 DNS 更新，不参与故障判断"
                  description="请不要同时启用 dnsmgr 自带的容灾切换策略。API Key 使用 ENCRYPTION_KEY 加密保存，签名请求只上传 uid、时间戳和签名，不上传 API Key。"
                />
                <Form
                  form={dnsmgrForm}
                  layout="vertical"
                  initialValues={{ enabled: false }}
                  onFinish={async (values) => {
                    setSavingDnsmgr(true)
                    try {
                      await saveDnsmgr(values)
                    } catch (err) {
                      message.error(getErrorMessage(err, '保存 dnsmgr 配置失败'))
                    } finally {
                      setSavingDnsmgr(false)
                    }
                  }}
                >
                  <Form.Item name="enabled" label="启用 dnsmgr 联动" valuePropName="checked">
                    <Switch checkedChildren="启用" unCheckedChildren="停用" />
                  </Form.Item>
                  <Form.Item
                    name="base_url"
                    label="dnsmgr 地址"
                    rules={[{ required: true, message: '请输入完整 dnsmgr 地址' }]}
                    extra="例如 https://dns.example.com，不要填写末尾的 /api。"
                  >
                    <Input placeholder="https://dns.example.com" autoComplete="off" />
                  </Form.Item>
                  <Form.Item
                    name="uid"
                    label="数字用户 ID（uid）"
                    rules={[{ required: true, message: '请输入 dnsmgr 数字用户 ID' }]}
                  >
                    <InputNumber min={1} precision={0} style={{ width: '100%' }} />
                  </Form.Item>
                  <Form.Item
                    name="apikey"
                    label={dnsmgrConfig?.apikey_set ? 'API Key（已设置）' : 'API Key'}
                    rules={
                      dnsmgrConfig?.apikey_set
                        ? []
                        : [{ required: true, message: '首次保存必须填写 API Key' }]
                    }
                    extra={dnsmgrConfig?.apikey_set ? '留空表示保留当前 API Key。' : undefined}
                  >
                    <Input.Password
                      placeholder={dnsmgrConfig?.apikey_set ? '留空保留当前 API Key' : '请输入 API Key'}
                      autoComplete="new-password"
                    />
                  </Form.Item>
                  <Space wrap>
                    <Button type="primary" htmlType="submit" loading={savingDnsmgr}>
                      保存配置
                    </Button>
                    <Button onClick={() => void testDnsmgr()} loading={testingDnsmgr}>
                      保存并测试连接
                    </Button>
                  </Space>
                </Form>
              </Card>
            ),
          },
          {
            key: 'startup-template',
            label: '开机脚本模板',
            children: <StartupTemplateTab />,
          },
          {
            key: 'notifications',
            label: '事件通知',
            children: (
              <Card
                title="事件通知"
                loading={loading}
                style={{ maxWidth: FORM_MAX_WIDTH }}
                extra={
                  <Tag color={notificationConfig?.enabled ? 'green' : 'default'}>
                    {notificationConfig?.enabled ? '已启用' : '未启用'}
                  </Tag>
                }
              >
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 16 }}
                  message="入口切换、自动换 IP、流量超限关机和节点服务异常时发送通知"
                  description="Webhook 地址可能包含 token，因此同样加密保存且不会回显。Telegram 地址需自行带上 chat_id 查询参数。"
                />
                <Form
                  form={notificationForm}
                  layout="vertical"
                  initialValues={{ enabled: false, provider: 'generic' }}
                  onFinish={async (values) => {
                    setSavingNotification(true)
                    try {
                      await saveNotification(values)
                    } catch (err) {
                      message.error(getErrorMessage(err, '保存通知配置失败'))
                    } finally {
                      setSavingNotification(false)
                    }
                  }}
                >
                  <Form.Item name="enabled" label="启用事件通知" valuePropName="checked">
                    <Switch checkedChildren="启用" unCheckedChildren="停用" />
                  </Form.Item>
                  <Form.Item name="provider" label="通知类型" rules={[{ required: true }]}>
                    <Select
                      options={[
                        { value: 'generic', label: '通用 JSON Webhook' },
                        { value: 'telegram', label: 'Telegram Bot' },
                        { value: 'bark', label: 'Bark' },
                        { value: 'wecom', label: '企业微信机器人' },
                      ]}
                    />
                  </Form.Item>
                  <Form.Item
                    name="webhook_url"
                    label={notificationConfig?.webhook_url_set ? 'Webhook 地址（已设置）' : 'Webhook 地址'}
                    rules={
                      notificationConfig?.webhook_url_set
                        ? []
                        : [{ required: true, message: '首次保存必须填写 Webhook 地址' }]
                    }
                    extra={notificationConfig?.webhook_url_set ? '留空表示保留当前地址。' : undefined}
                  >
                    <Input.Password
                      placeholder={notificationConfig?.webhook_url_set ? '留空保留当前地址' : 'https://...'}
                      autoComplete="new-password"
                    />
                  </Form.Item>
                  <Space wrap>
                    <Button type="primary" htmlType="submit" loading={savingNotification}>
                      保存通知配置
                    </Button>
                    <Button onClick={() => void testNotification()} loading={testingNotification}>
                      保存并发送测试通知
                    </Button>
                  </Space>
                </Form>
              </Card>
            ),
          },
        ]}
      />
    </PageContainer>
  )
}
