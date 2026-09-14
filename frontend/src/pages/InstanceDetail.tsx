import {
  Alert,
  Button,
  Card,
  Col,
  Form,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Typography,
  Statistic,
  message,
} from 'antd'
import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import api, {
  EntryPoint,
  Instance,
  OperationLog,
  OperationLogList,
  V2NodeConfigHealth,
  getErrorMessage,
} from '../api/client'
import dayjs from 'dayjs'
import { formatRegion } from '../utils/regions'
import { useAuth } from '../auth/AuthContext'
import { actionMeta, statusMeta } from '../utils/operationLogs'
import { monitorStatusMeta } from '../utils/status'

interface Xiaov2boardNode {
  id: number
  type: string
  name?: string
  host?: string
  port?: number | string | null
  protocol?: string | null
  available_status?: number
  last_check_at?: number | string | null
  upload_bytes?: number
  download_bytes?: number
  traffic_bytes?: number
  enabled?: boolean
  config_health?: V2NodeConfigHealth
}

export default function InstanceDetailPage() {
  const { user } = useAuth()
  const { region = '', name = '' } = useParams()
  const [search] = useSearchParams()
  const credentialId = search.get('credential_id') || undefined
  const [inst, setInst] = useState<Instance | null>(null)
  const [loading, setLoading] = useState(true)
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>('day')
  const [points, setPoints] = useState<{ time: string; in_mb: number; out_mb: number }[]>([])
  const [monitorForm] = Form.useForm()
  const [savingMonitor, setSavingMonitor] = useState(false)
  const [probing, setProbing] = useState(false)
  const [panelNodes, setPanelNodes] = useState<Xiaov2boardNode[]>([])
  const [entries, setEntries] = useState<EntryPoint[]>([])
  const [entryForm] = Form.useForm()
  const [entryMode, setEntryMode] = useState<string>('instance')
  const [savingEntry, setSavingEntry] = useState(false)
  const [rootPassword, setRootPassword] = useState<string | null | undefined>(undefined)
  const [loadingPassword, setLoadingPassword] = useState(false)
  const [recentOperations, setRecentOperations] = useState<OperationLog[]>([])
  const selectedMonitorBinding = Form.useWatch('node_binding', monitorForm)

  const params = credentialId ? { credential_id: credentialId } : {}
  const selectedMonitorNode = panelNodes.find(
    (node) => `${node.type}:${node.id}` === selectedMonitorBinding,
  )
  const udpMonitorNode = ['hysteria2', 'tuic'].includes(
    String(selectedMonitorNode?.protocol || '').trim().toLowerCase(),
  )

  useEffect(() => {
    if (udpMonitorNode) monitorForm.setFieldValue('auto_change_ip', false)
  }, [monitorForm, udpMonitorNode])

  const loadRecentOperations = async () => {
    try {
      const res = await api.get<OperationLogList>('/logs/operations', {
        params: { target: name, region, limit: 20, offset: 0 },
      })
      setRecentOperations(res.data.items)
    } catch {
      setRecentOperations([])
    }
  }

  const load = async () => {
    setLoading(true)
    try {
      const res = await api.get<Instance>(`/instances/${region}/${name}`, { params })
      setInst(res.data)
      setRootPassword(undefined)
      monitorForm.setFieldsValue({
        monitor_enabled: Boolean(res.data.monitor_enabled),
        monitor_port: res.data.monitor_port || 443,
        monitor_failure_threshold: res.data.monitor_failure_threshold || 3,
        monitor_cooldown_minutes: res.data.monitor_cooldown_minutes || 360,
        entry_failover_cooldown_minutes: res.data.entry_failover_cooldown_minutes || 10,
        entry_failover_max_changes_per_day: res.data.entry_failover_max_changes_per_day || 12,
        auto_change_ip: Boolean(res.data.auto_change_ip),
        node_binding:
          res.data.xiaov2board_node_type && res.data.xiaov2board_node_id
            ? `${res.data.xiaov2board_node_type}:${res.data.xiaov2board_node_id}`
            : undefined,
      })
      const mode = res.data.active_entry_id ? String(res.data.active_entry_id) : 'instance'
      setEntryMode(mode)
      entryForm.setFieldsValue({ entry_mode: mode })
      void loadRecentOperations()
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  const loadMetrics = async (p: 'day' | 'week' | 'month') => {
    try {
      const res = await api.get(`/metrics/${region}/${name}`, {
        params: { period: p, ...params },
      })
      setPoints(
        (res.data.points || []).map(
          (pt: { timestamp: string; network_in_bytes: number; network_out_bytes: number }) => ({
            time: dayjs(pt.timestamp).format(p === 'day' ? 'HH:mm' : 'MM-DD HH:mm'),
            in_mb: Number((pt.network_in_bytes / (1024 * 1024)).toFixed(2)),
            out_mb: Number((pt.network_out_bytes / (1024 * 1024)).toFixed(2)),
          }),
        ),
      )
    } catch (err) {
      message.error(getErrorMessage(err))
    }
  }

  useEffect(() => {
    void load()
  }, [region, name, credentialId])

  useEffect(() => {
    void loadMetrics(period)
  }, [region, name, period, credentialId])

  const loadPanelNodes = async (showError = true) => {
    if (!user?.is_admin) return
    try {
      const res = await api.get<{ nodes: Xiaov2boardNode[] }>('/integrations/xiaov2board/nodes')
      setPanelNodes(res.data.nodes || [])
    } catch (err) {
      setPanelNodes([])
      if (showError) message.error(getErrorMessage(err, 'Xiaov2board 未配置或连接失败'))
    }
  }

  useEffect(() => {
    void loadPanelNodes(false)
  }, [user?.is_admin])

  useEffect(() => {
    void api.get<EntryPoint[]>('/entries')
      .then((res) => setEntries(res.data))
      .catch(() => setEntries([]))
  }, [])

  const saveMonitor = async (values: Record<string, unknown>) => {
    setSavingMonitor(true)
    try {
      const binding = String(values.node_binding || '')
      const [nodeType, nodeId] = binding ? binding.split(':') : ['', '']
      const payload: Record<string, unknown> = {
        monitor_enabled: Boolean(values.monitor_enabled),
        monitor_port: Number(values.monitor_port || 443),
        monitor_failure_threshold: Number(values.monitor_failure_threshold || 3),
        monitor_cooldown_minutes: Number(values.monitor_cooldown_minutes || 360),
        entry_failover_cooldown_minutes: Number(values.entry_failover_cooldown_minutes || 10),
        entry_failover_max_changes_per_day: Number(values.entry_failover_max_changes_per_day || 12),
        auto_change_ip: Boolean(values.auto_change_ip),
      }
      if (user?.is_admin) {
        payload.xiaov2board_node_type = nodeType || null
        payload.xiaov2board_node_id = nodeId ? Number(nodeId) : null
      }
      const res = await api.patch<Instance>(`/instances/${region}/${name}/settings`, payload, {
        params,
      })
      setInst(res.data)
      message.success('连通性监控设置已保存')
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setSavingMonitor(false)
    }
  }

  const saveEntry = async (values: Record<string, unknown>) => {
    setSavingEntry(true)
    try {
      const mode = String(values.entry_mode || 'instance')
      const payload = mode === 'manual'
        ? { manual_host: String(values.manual_host || ''), manual_port: Number(values.manual_port) }
        : { entry_id: mode === 'instance' ? null : Number(mode) }
      const res = await api.patch<Instance>(`/instances/${region}/${name}/entry`, payload, { params })
      setInst(res.data)
      const selected = res.data.active_entry_id ? String(res.data.active_entry_id) : 'instance'
      setEntryMode(selected)
      entryForm.setFieldValue('entry_mode', selected)
      const entryRes = await api.get<EntryPoint[]>('/entries')
      setEntries(entryRes.data)
      message.success('当前入口已探测并同步到面板节点')
    } catch (err) {
      message.error(getErrorMessage(err, '切换入口失败'))
    } finally {
      setSavingEntry(false)
    }
  }

  const runProbe = async () => {
    setProbing(true)
    try {
      const port = Number(monitorForm.getFieldValue('monitor_port') || 443)
      const res = await api.post(`/instances/${region}/${name}/probe`, null, {
        params: { ...params, port },
      })
      if (res.data.reachable) message.success(res.data.message)
      else message.warning(res.data.message)
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setProbing(false)
    }
  }

  const viewRootPassword = async () => {
    if (rootPassword !== undefined) {
      setRootPassword(undefined)
      return
    }
    setLoadingPassword(true)
    try {
      const res = await api.get<{ root_password: string | null }>(
        `/instances/${region}/${name}/credentials`,
        { params },
      )
      setRootPassword(res.data.root_password)
      if (res.data.root_password === null) {
        setInst((current) => current ? { ...current, root_password_saved: false } : current)
      }
    } catch (err) {
      message.error(getErrorMessage(err, '读取实例登录密码失败'))
    } finally {
      setLoadingPassword(false)
    }
  }

  const copyRootPassword = async () => {
    if (!rootPassword) return
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(rootPassword)
      } else {
        const textarea = document.createElement('textarea')
        textarea.value = rootPassword
        textarea.style.position = 'fixed'
        textarea.style.opacity = '0'
        document.body.appendChild(textarea)
        textarea.select()
        const copied = document.execCommand('copy')
        document.body.removeChild(textarea)
        if (!copied) throw new Error('copy command failed')
      }
      message.success('登录密码已复制')
    } catch {
      message.error('复制失败，请手动复制')
    }
  }

  if (loading && !inst) return <Spin />

  if (!inst) {
    return <Alert type="error" message="实例不存在或加载失败" />
  }

  const boundNode = panelNodes.find(
    (node) =>
      node.id === inst.xiaov2board_node_id && node.type === inst.xiaov2board_node_type,
  )
  const panelTrafficGb = Number(
    ((boundNode?.traffic_bytes || 0) / (1024 * 1024 * 1024)).toFixed(2),
  )
  const awsTrafficGb = Number(inst.traffic?.total_gb || 0)
  const trafficDifferenceGb = Number(Math.abs(awsTrafficGb - panelTrafficGb).toFixed(2))
  const trafficDifferenceRatio =
    Math.max(awsTrafficGb, panelTrafficGb) > 0
      ? trafficDifferenceGb / Math.max(awsTrafficGb, panelTrafficGb)
      : 0
  const trafficDiverged = Boolean(boundNode) && trafficDifferenceGb >= 1 && trafficDifferenceRatio >= 0.3
  const monitorMeta = monitorStatusMeta[inst.monitor_status || 'disabled'] || {
    label: inst.monitor_status || '未知',
    color: 'default',
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <div>
          <Typography.Title level={3} style={{ margin: 0 }}>
            {inst.name}
          </Typography.Title>
          <Typography.Text type="secondary">
            {inst.account_label ? `[${inst.account_label}] ` : ''}
            {formatRegion(inst.region)} · <Tag>{inst.state}</Tag>
          </Typography.Text>
        </div>
        <Space>
          <Button>
            <Link to="/instances">返回列表</Link>
          </Button>
          <Button onClick={() => void load()}>刷新</Button>
        </Space>
      </div>

      <Card title="实例与节点联动状态">
        <Row gutter={[16, 16]}>
          <Col xs={24} sm={12} lg={6}>
            <Statistic title="AWS 实例" value={inst.state} />
            <Typography.Text type="secondary">公网 IP：{inst.public_ip || '-'}</Typography.Text>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Statistic title="连通性监控" value={monitorMeta.label} />
            <Typography.Text type="secondary">
              {inst.monitor_enabled ? `端口 ${inst.monitor_port} · 失败 ${inst.monitor_failures || 0} 次` : '未开启'}
            </Typography.Text>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Statistic
              title="面板节点"
              value={
                boundNode
                  ? Number(boundNode.available_status || 0) > 0
                    ? '在线'
                    : '离线'
                  : inst.xiaov2board_node_id
                    ? '读取失败'
                    : '未绑定'
              }
            />
            <Typography.Text type="secondary">
              {boundNode
                ? `${boundNode.name || '节点'} · ${boundNode.type}#${boundNode.id}`
                : '可在下方绑定'}
            </Typography.Text>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Statistic
              title="IP 同步"
              value={
                boundNode?.host && inst.public_ip
                  ? boundNode.host === inst.public_ip
                    ? '一致'
                    : '不一致'
                  : '-'
              }
              valueStyle={
                boundNode?.host && inst.public_ip && boundNode.host !== inst.public_ip
                  ? { color: '#cf1322' }
                  : undefined
              }
            />
            <Typography.Text type="secondary">面板 Host：{boundNode?.host || '-'}</Typography.Text>
          </Col>
        </Row>
        <Row gutter={[16, 16]} style={{ marginTop: 20 }}>
          <Col xs={24} md={8}>
            <Statistic title="AWS 当月 NetworkIn+Out" value={awsTrafficGb} suffix="GB" />
          </Col>
          <Col xs={24} md={8}>
            <Statistic title="面板节点上报流量" value={boundNode ? panelTrafficGb : '-'} suffix={boundNode ? 'GB' : undefined} />
          </Col>
          <Col xs={24} md={8}>
            <Statistic
              title="流量差值"
              value={boundNode ? trafficDifferenceGb : '-'}
              suffix={boundNode ? 'GB' : undefined}
              valueStyle={trafficDiverged ? { color: '#cf1322' } : undefined}
            />
          </Col>
        </Row>
        {trafficDiverged ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 16 }}
            message="AWS 与面板流量差异较大"
            description="两者统计口径和重置时间可能不同；持续偏差可能表示面板漏计、非代理流量或异常占用。"
          />
        ) : null}
        {boundNode?.config_health ? (
          boundNode.config_health.ok ? (
            <Alert
              type="success"
              showIcon
              style={{ marginTop: 16 }}
              message="节点配置体检通过"
              description="未发现与 v2node 协议定义冲突的字段。"
            />
          ) : (
            <Alert
              type="warning"
              showIcon
              style={{ marginTop: 16 }}
              message={`节点配置体检发现 ${boundNode.config_health.issues.length} 项问题`}
              description={
                <Space direction="vertical" size={8}>
                  {boundNode.config_health.issues.map((issue) => (
                    <div key={`${issue.code}:${issue.field}`}>
                      <Typography.Text strong>{issue.message}</Typography.Text>
                      <br />
                      <Typography.Text type="secondary">处理建议：{issue.fix}</Typography.Text>
                    </div>
                  ))}
                </Space>
              }
            />
          )
        ) : null}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} md={8}>
          <Card title="基本信息">
            <p>AWS 凭证：{inst.account_label || (inst.credential_id ? `#${inst.credential_id}` : '-')}</p>
            <p>公网 IP：{inst.public_ip || '-'}</p>
            <p>内网 IP：{inst.private_ip || '-'}</p>
            <p>
              登录密码：
              {inst.root_password_saved === false || rootPassword === null ? (
                <Typography.Text type="secondary">未记录（创建时未保存）</Typography.Text>
              ) : (
                <Space size="small">
                  <Typography.Text code copyable={false}>
                    {rootPassword ?? '••••••••'}
                  </Typography.Text>
                  <Button size="small" loading={loadingPassword} onClick={() => void viewRootPassword()}>
                    {rootPassword === undefined ? '查看' : '隐藏'}
                  </Button>
                  {rootPassword ? (
                    <Button size="small" onClick={() => void copyRootPassword()}>
                      复制
                    </Button>
                  ) : null}
                </Space>
              )}
            </p>
            <p>静态 IP：{inst.is_static_ip ? inst.static_ip_name || '是' : '否'}</p>
            <p>镜像：{inst.blueprint_name || inst.blueprint_id || '-'}</p>
            <p>套餐：{inst.bundle_id || '-'}</p>
            <p>
              AWS 当月指标流量：{inst.traffic?.total_gb ?? 0} GB
              {inst.traffic?.over_limit ? (
                <Tag color="red" style={{ marginLeft: 8 }}>
                  超限
                </Tag>
              ) : null}
            </p>
            <p>
              最近同步：
              {inst.traffic?.last_synced_at
                ? dayjs(inst.traffic.last_synced_at).format('YYYY-MM-DD HH:mm')
                : '尚未同步'}
            </p>
            <p>月限额：{inst.monthly_limit_gb ?? inst.traffic?.limit_gb ?? '未设置'} GB</p>
            <p>
              超限自动关机：
              {inst.auto_stop_on_limit ? (
                <Tag color="orange">已开启</Tag>
              ) : (
                <Tag>仅告警</Tag>
              )}
            </p>
            <p>备注：{inst.note || '-'}</p>
          </Card>
        </Col>
        <Col xs={24} md={16}>
          <Card
            title="AWS Lightsail 实际网络指标"
            extra={
              <Select
                value={period}
                style={{ width: 120 }}
                onChange={(v) => setPeriod(v)}
                options={[
                  { value: 'day', label: '近 24 小时' },
                  { value: 'week', label: '近 7 天' },
                  { value: 'month', label: '近 30 天' },
                ]}
              />
            }
          >
            <div style={{ width: '100%', height: 320 }}>
              <ResponsiveContainer>
                <LineChart data={points}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="time" minTickGap={24} />
                  <YAxis unit=" MB" />
                  <Tooltip />
                  <Legend />
                  <Line type="monotone" dataKey="in_mb" name="入站 MB" stroke="#1677ff" dot={false} />
                  <Line type="monotone" dataKey="out_mb" name="出站 MB" stroke="#52c41a" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </Card>
        </Col>
      </Row>

      <Card title="当前入口" style={{ marginBottom: 16 }}>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="入口与 Lightsail 落地实例分离"
          description="切换前会先探测目标；可达后才一次性同步面板节点的 host 和 port。选择实例公网 IP 可退出入口池模式。"
        />
        <Form form={entryForm} layout="vertical" onFinish={(values) => void saveEntry(values)}>
          <Row gutter={16}>
            <Col xs={24} md={12}>
              <Form.Item name="entry_mode" label="当前入口" rules={[{ required: true }]}>
                <Select
                  onChange={(value) => setEntryMode(value)}
                  options={[
                    { value: 'instance', label: `实例公网 IP（${inst.public_ip || '-'}:${inst.monitor_port || 443}）` },
                    ...entries.map((entry) => ({
                      value: String(entry.id),
                      label: `${entry.status === 'healthy' ? '健康' : entry.status === 'unhealthy' ? '不可达' : '未知'} · ${entry.name} · ${entry.host}:${entry.service_port}`,
                    })),
                    { value: 'manual', label: '手动填写 host / port' },
                  ]}
                />
              </Form.Item>
            </Col>
            {entryMode === 'manual' ? (
              <>
                <Col xs={24} md={8}><Form.Item name="manual_host" label="手动 Host" rules={[{ required: true }]}><Input /></Form.Item></Col>
                <Col xs={24} md={4}><Form.Item name="manual_port" label="端口" rules={[{ required: true }]}><InputNumber min={1} max={65535} style={{ width: '100%' }} /></Form.Item></Col>
              </>
            ) : null}
          </Row>
          <Button type="primary" htmlType="submit" loading={savingEntry} disabled={!inst.xiaov2board_node_id}>探测并切换入口</Button>
          {!inst.xiaov2board_node_id ? <Typography.Text type="secondary" style={{ marginLeft: 12 }}>请先在下方绑定面板节点</Typography.Text> : null}
        </Form>
      </Card>

      <Card
        title="连通性监控与自动换 IP"
        extra={
          <Tag color={monitorMeta.color}>{monitorMeta.label}</Tag>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="检测含义"
          description="管理机探测当前入口；未绑定入口时继续探测实例公网 IP。TCP 连续失败但面板心跳在线才判断为单向封锁并触发切换；两路都失败表示服务故障，只告警。"
        />
        <Typography.Paragraph type="secondary">
          开机自动部署的详细日志保存在机器本地{' '}
          <Typography.Text code>/var/log/lightsail-v2node-deploy.log</Typography.Text>
          ，平台侧不收集。
        </Typography.Paragraph>
        {inst.monitor_message ? (
          <Typography.Paragraph type="secondary">
            最近结果：{inst.monitor_message}
            {inst.monitor_last_checked_at
              ? ` · ${dayjs(inst.monitor_last_checked_at).format('YYYY-MM-DD HH:mm:ss')}`
              : ''}
          </Typography.Paragraph>
        ) : null}
        <Form form={monitorForm} layout="vertical" onFinish={(v) => void saveMonitor(v)}>
          <Row gutter={16}>
            <Col xs={24} md={6}>
              <Form.Item name="monitor_enabled" label="定时探测" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="monitor_port" label="TCP 端口" rules={[{ required: true }]}>
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="monitor_failure_threshold" label="连续失败阈值">
                <InputNumber min={2} max={10} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="monitor_cooldown_minutes" label="换 IP 冷却（分钟）">
                <InputNumber min={30} max={10080} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="entry_failover_cooldown_minutes" label="入口切换冷却（分钟）">
                <InputNumber min={1} max={1440} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="entry_failover_max_changes_per_day" label="入口切换上限（24 小时）">
                <InputNumber min={1} max={144} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            name="auto_change_ip"
            label="达到阈值后自动换静态 IP"
            valuePropName="checked"
            extra={
              udpMonitorNode
                ? 'Hysteria2/TUIC 是 UDP 协议，无法进行独立 TCP 探测；仅依据面板心跳时禁止自动切换入口或更换 IP。'
                : '默认关闭。TCP 连续失败但面板心跳仍在线时，先秒切健康入口；入口池耗尽才尝试 AWS 换 IP。两路都失败只告警。'
            }
            dependencies={["monitor_enabled", "node_binding"]}
            rules={[
              ({ getFieldValue }) => ({
                validator: async (_, enabled) => {
                  if (!enabled) return
                  if (!getFieldValue('monitor_enabled')) throw new Error('请先开启定时探测')
                  if (!getFieldValue('node_binding')) throw new Error('请先绑定面板节点')
                },
              }),
            ]}
          >
            <Switch disabled={udpMonitorNode} />
          </Form.Item>
          {user?.is_admin ? (
            <Form.Item
              name="node_binding"
              label="绑定 Xiaov2board 节点"
              extra="可不绑定。绑定后，手动或自动换 IP 都会同步节点 host；同步失败会回滚 AWS 静态 IP。"
            >
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="选择节点（需先在服务器 .env 配置面板）"
                options={panelNodes.map((node) => ({
                  value: `${node.type}:${node.id}`,
                  label: `${node.available_status ? '在线' : '离线'} · ${node.name || '节点'} · ${node.protocol || node.type} · ${node.type}#${node.id} · ${node.host || '-'}`,
                }))}
                dropdownRender={(menu) => (
                  <>
                    {menu}
                    <Button type="link" onClick={() => void loadPanelNodes(true)}>
                      刷新面板节点
                    </Button>
                  </>
                )}
              />
            </Form.Item>
          ) : null}
          <Space>
            <Button onClick={() => void runProbe()} loading={probing}>
              立即测试
            </Button>
            <Button type="primary" htmlType="submit" loading={savingMonitor}>
              保存设置
            </Button>
          </Space>
        </Form>
      </Card>

      <Card title="最近操作">
        <Table<OperationLog>
          rowKey="id"
          size="small"
          dataSource={recentOperations}
          pagination={false}
          locale={{ emptyText: '暂无操作记录' }}
          columns={[
            {
              title: '时间',
              width: 170,
              render: (_, row) => dayjs(row.created_at).format('YYYY-MM-DD HH:mm:ss'),
            },
            {
              title: '动作',
              dataIndex: 'action',
              width: 150,
              render: (value: string) => {
                const meta = actionMeta(value)
                return <Tag color={meta.color}>{meta.label}</Tag>
              },
            },
            {
              title: '状态',
              dataIndex: 'status',
              width: 120,
              render: (value: string) => {
                const meta = statusMeta(value)
                return <Tag color={meta.color}>{meta.label}</Tag>
              },
            },
            { title: '消息', dataIndex: 'message', render: (value) => value || '-' },
          ]}
        />
      </Card>
    </Space>
  )
}
