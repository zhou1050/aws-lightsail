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
  Modal,
  Descriptions,
} from 'antd'
import TrafficCycle from '../components/TrafficCycle'
import PageHeader, { PageContainer } from '../components/PageHeader'
import SshTerminal from '../components/SshTerminal'
import InstancePerformance from '../components/InstancePerformance'
import InstanceMaintenance from '../components/InstanceMaintenance'
import StartupScriptHints from '../components/StartupScriptHints'
import VariablesEditor, { rowsToVariables, variablesToRows } from '../components/VariablesEditor'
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
  Instance,
  IpChangePlan,
  OperationLog,
  OperationLogList,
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
}

type ExecResult = {
  exit_status: number | null
  stdout: string
  stderr: string
  truncated: boolean
  timed_out: boolean
  duration_ms: number
}

export default function InstanceDetailPage() {
  const { user } = useAuth()
  const { region = '', name = '' } = useParams()
  const [search] = useSearchParams()
  const credentialId = search.get('credential_id') || undefined
  const [inst, setInst] = useState<Instance | null>(null)
  const [terminalOpen, setTerminalOpen] = useState(false)
  const [powerBusy, setPowerBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>('day')
  const [points, setPoints] = useState<{ time: string; in_mb: number; out_mb: number }[]>([])
  const [monitorForm] = Form.useForm()
  const [savingMonitor, setSavingMonitor] = useState(false)
  const [scriptForm] = Form.useForm()
  const [savingScript, setSavingScript] = useState(false)
  const [ipPlan, setIpPlan] = useState<IpChangePlan | null>(null)
  const [probing, setProbing] = useState(false)
  const [panelNodes, setPanelNodes] = useState<Xiaov2boardNode[]>([])
  const [rootPassword, setRootPassword] = useState<string | null | undefined>(undefined)
  const [loadingPassword, setLoadingPassword] = useState(false)
  const [recentOperations, setRecentOperations] = useState<OperationLog[]>([])
  const [execCommand, setExecCommand] = useState('')
  const [execTimeout, setExecTimeout] = useState(30)
  const [execRunning, setExecRunning] = useState(false)
  const [execResult, setExecResult] = useState<ExecResult | null>(null)
  const [execError, setExecError] = useState<string | null>(null)
  const selectedMonitorBinding = Form.useWatch('node_binding', monitorForm)

  const params = credentialId ? { credential_id: credentialId } : {}

  const power = (action: 'start' | 'stop' | 'reboot') => {
    const label = { start: '开机', stop: '关机', reboot: '重启' }[action]
    Modal.confirm({ title: `确认${label} ${name}？`, content: '电源操作可能中断正在运行的服务。', okText: `确认${label}`, cancelText: '取消', onOk: async () => {
      setPowerBusy(true)
      try {
        const response = await api.post(`/instances/${encodeURIComponent(region)}/${encodeURIComponent(name)}/${action}`, null, { params })
        message.success(response.data.message)
        setInst((value) => value ? { ...value, state: action === 'start' ? 'starting' : action === 'stop' ? 'stopping' : 'pending' } : value)
      } catch (err) { message.error(getErrorMessage(err)) } finally { setPowerBusy(false) }
    } })
  }
  const runExec = async () => {
    if (!execCommand.trim()) return
    setExecRunning(true)
    setExecError(null)
    setExecResult(null)
    try {
      const res = await api.post<ExecResult>(
        `/instances/${region}/${name}/exec`,
        { command: execCommand, timeout_seconds: execTimeout },
        { params, timeout: (execTimeout + 30) * 1000 },
      )
      setExecResult(res.data)
    } catch (err) {
      setExecError(getErrorMessage(err))
    } finally {
      setExecRunning(false)
    }
  }
  const selectedMonitorNode = panelNodes.find(
    (node) => `${node.type}:${node.id}` === selectedMonitorBinding,
  )
  const udpMonitorNode = ['hysteria2', 'tuic'].includes(
    String(selectedMonitorNode?.protocol || '').trim().toLowerCase(),
  )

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
        auto_change_ip: Boolean(res.data.auto_change_ip),
        node_binding:
          res.data.xiaov2board_node_type && res.data.xiaov2board_node_id
            ? `${res.data.xiaov2board_node_type}:${res.data.xiaov2board_node_id}`
            : undefined,
      })
      scriptForm.setFieldsValue({
        startup_script: res.data.startup_script || '',
        startup_script_mode: res.data.startup_script_mode || 'once',
        variable_rows: variablesToRows(res.data.startup_variables),
      })
      void loadRecentOperations()
      void loadIpPlan()
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  const loadIpPlan = async () => {
    try {
      const res = await api.get<IpChangePlan>(`/instances/${region}/${name}/ip-change-plan`, { params })
      setIpPlan(res.data)
    } catch {
      setIpPlan(null)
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

  const saveScript = async (values: Record<string, unknown>) => {
    setSavingScript(true)
    try {
      const payload = {
        startup_script: String(values.startup_script || ''),
        startup_script_mode: String(values.startup_script_mode || 'once'),
        startup_variables: rowsToVariables(values.variable_rows as never),
      }
      const res = await api.patch<Instance>(`/instances/${region}/${name}/settings`, payload, {
        params,
      })
      setInst(res.data)
      scriptForm.setFieldsValue({
        startup_script: res.data.startup_script || '',
        variable_rows: variablesToRows(res.data.startup_variables),
      })
      message.success('开机脚本已保存（只对下一次换机生效，不会推送到当前运行的实例）')
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setSavingScript(false)
    }
  }

  const followDefaultTemplate = async () => {
    await saveScript({
      ...scriptForm.getFieldsValue(),
      startup_script: '',
    })
  }

  const loadDefaultIntoEditor = async () => {
    try {
      const res = await api.get<{ script: string | null }>('/startup-script/default')
      scriptForm.setFieldsValue({ startup_script: res.data.script || '' })
      message.info('已载入全局默认模板，可在此基础上修改后保存为本实例自己的脚本')
    } catch (err) {
      message.error(getErrorMessage(err))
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
    <PageContainer>
      <PageHeader
        title={inst.name}
        tags={<Tag>{inst.state}</Tag>}
        subtitle={`${inst.account_label ? `[${inst.account_label}] ` : ''}${formatRegion(inst.region)}`}
        extra={<>
          <Button>
            <Link to="/instances">返回列表</Link>
          </Button>
          <Button onClick={() => void load()}>刷新</Button>
        </>}
      />

      <SshTerminal instance={terminalOpen ? inst : null} onClose={() => setTerminalOpen(false)} />
      <Card title="快捷操作与配置">
        <Space wrap style={{ marginBottom: 16 }}>
          <Button type="primary" disabled={inst.state !== 'stopped' || powerBusy} onClick={() => power('start')}>开机</Button>
          <Button danger disabled={inst.state !== 'running' || powerBusy} onClick={() => power('stop')}>关机</Button>
          <Button disabled={inst.state !== 'running' || powerBusy} onClick={() => power('reboot')}>重启</Button>
          {user?.is_admin && <Button disabled={inst.state !== 'running' || !inst.public_ip || !inst.blueprint_id || /windows|^win_|freebsd/i.test(inst.blueprint_id)} onClick={() => setTerminalOpen(true)}>SSH 登录</Button>}
          {user?.is_admin && <Button onClick={() => document.getElementById('instance-remote-command')?.scrollIntoView({ behavior: 'smooth' })}>执行脚本 / 命令</Button>}
        </Space>
        <Descriptions size="small" bordered column={{ xs: 1, sm: 2, lg: 4 }} items={[
          { key: 'state', label: '电源状态', children: inst.state },
          { key: 'system', label: '操作系统', children: inst.blueprint_name || inst.blueprint_id || '未知' },
          { key: 'cpu', label: 'CPU', children: inst.cpu_count == null ? 'AWS 未返回' : `${inst.cpu_count} vCPU` },
          { key: 'ram', label: '内存容量', children: inst.ram_size_gb == null ? 'AWS 未返回' : `${inst.ram_size_gb} GB` },
          { key: 'disk', label: '磁盘配置', children: inst.disks?.length ? inst.disks.map((d) => `${d.is_system ? '系统盘' : '数据盘'} ${d.size_gb ?? '未知'} GB`).join('；') : 'AWS 未返回' },
          { key: 'zone', label: '可用区', children: inst.availability_zone || '未知' },
          { key: 'ip', label: '公网 IP', children: inst.public_ip || '无' },
          { key: 'created', label: '创建时间', children: inst.created_at ? dayjs(inst.created_at).format('YYYY-MM-DD HH:mm') : '未知' },
        ]} />
      </Card>
      <InstancePerformance instance={inst} />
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
            {user?.is_admin && <InstanceMaintenance
              instance={inst}
              onPasswordSaved={() => {
                setRootPassword(undefined)
                setInst((current) => current ? { ...current, root_password_saved: true } : current)
              }}
            />}
            <p>静态 IP：{inst.is_static_ip ? inst.static_ip_name || '是' : '否'}</p>
            <p>镜像：{inst.blueprint_name || inst.blueprint_id || '-'}</p>
            <p>套餐：{inst.bundle_id || '-'}</p>
            <p>月总流量（AWS 分配）：{inst.monthly_transfer_gb == null ? '未提供' : inst.monthly_transfer_gb + ' GB'}</p>
            <p>平台月门限：{inst.monthly_limit_gb == null ? '未单独设置' : inst.monthly_limit_gb + ' GB'}（与套餐总量独立）</p>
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
            <p><TrafficCycle /></p>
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
          description="管理机探测实例公网 IP。TCP 连续失败但面板心跳在线才判断为单向封锁并触发自动换 IP；两路都失败表示服务故障，只告警。"
        />
        {ipPlan?.bound ? (
          <Alert
            type={ipPlan.ok ? 'success' : 'warning'}
            showIcon
            style={{ marginBottom: 16 }}
            message={ipPlan.ok ? '换 IP 联动' : '换 IP 联动：目前无法执行'}
            description={ipPlan.message}
          />
        ) : null}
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
          </Row>
          <Form.Item
            name="auto_change_ip"
            label="达到阈值后自动换静态 IP"
            valuePropName="checked"
            extra={
              udpMonitorNode
                ? 'Hysteria2/TUIC 是 UDP 协议：TCP 探测只判断 IP 是否被封，连上或被拒绝都算 IP 可达，超时算被封；连续超时但面板心跳在线时换 AWS 静态 IP（节点 host 是域名则改联动的 DNS 记录）。需要防火墙放行探测端口的 TCP，否则会被误判为超时。'
                : '默认关闭。TCP 连续失败但面板心跳仍在线时，换 AWS 静态 IP（节点 host 是域名则改联动的 DNS 记录）。两路都失败只告警。'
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
            <Switch />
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

      <Card title="开机脚本">
        {inst?.startup_script_pending ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 16 }}
            message="模板或变量已修改，尚未应用到运行中的实例"
            description="AWS 只在创建实例时读取开机脚本。当前运行的机器仍是旧内容；下次「一键换机」会注入新的，或自行登录机器手工执行。"
          />
        ) : null}
        {inst?.startup_script_source === 'default' ? (
          <Alert
            type="success"
            showIcon
            style={{ marginBottom: 16 }}
            message="本实例跟随全局默认模板"
            description={
              <>
                创建和换机时使用「面板与集成 → 开机脚本模板」里的内容，模板升级会自动流到本实例。需要不一样的地方，
                用下面的「变量」覆盖即可；确实要完全自定义再填写脚本。
              </>
            }
          />
        ) : inst?.startup_script_source === 'instance' ? (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="本实例使用自己的脚本"
            description="不再跟随全局默认模板。换机时原样继承；全局自定义变量仍然会代入。"
          />
        ) : (
          <Alert
            type="error"
            showIcon
            style={{ marginBottom: 16 }}
            message="没有任何开机脚本"
            description={
              <>
                本实例没有自己的脚本，全局默认模板也没有设置。此时换机会得到一台空机器，系统默认会拒绝。请先到
                <Link to="/integrations"> 面板与集成 → 开机脚本模板 </Link>
                设置，或在下面为本实例填写脚本。
              </>
            }
          />
        )}
        <StartupScriptHints />
        <Form form={scriptForm} layout="vertical" onFinish={(v) => void saveScript(v)}>
          <Form.Item
            label="本实例的变量（覆盖全局同名变量）"
            extra="例如 FORCE_PROFILE=4、MODE=3。留空则完全用全局值。"
          >
            <VariablesEditor />
          </Form.Item>
          <Form.Item
            name="startup_script_mode"
            label="脚本运行方式（仅本实例自己的脚本生效）"
            extra="Windows 仅支持首次启动；Linux 可安装为 systemd 服务，在每次开机时执行。"
          >
            <Select
              options={[
                { value: 'once', label: '仅首次启动执行' },
                { value: 'every_boot', label: 'Linux 每次开机执行' },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="startup_script"
            label="本实例自己的脚本（留空 = 跟随全局默认模板）"
            extra="可以只写一行命令，例如 wget -qO x.sh {{URL}} && bash x.sh 模式={{MODE|1}}。脚本加密保存，体积按字节校验：首次启动约 14KB，每次开机约 10KB。"
          >
            <Input.TextArea rows={8} maxLength={14000} showCount spellCheck={false} style={{ fontFamily: 'monospace' }} />
          </Form.Item>
          <Space wrap>
            <Button type="primary" htmlType="submit" loading={savingScript}>
              保存
            </Button>
            <Button onClick={() => void loadDefaultIntoEditor()}>载入全局模板到编辑框</Button>
            {inst?.startup_script_source === 'instance' ? (
              <Button onClick={() => void followDefaultTemplate()} loading={savingScript}>
                改回跟随全局模板
              </Button>
            ) : null}
          </Space>
        </Form>
      </Card>

      {user?.is_admin && (
        <Card id="instance-remote-command" title="远程脚本 / 命令">
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 16 }}
            message="以 root 身份通过 SSH 在这台机器上执行，等同于登录机器敲命令"
            description="使用创建时记录的登录密码，需要实例运行中且 22 端口放行；仅支持 Linux。操作日志仅记录执行结果，不记录命令正文和输出。"
          />
          <Space direction="vertical" style={{ width: '100%' }} size={12}>
            <Input.TextArea
              rows={4}
              value={execCommand}
              onChange={(e) => setExecCommand(e.target.value)}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') void runExec()
              }}
              placeholder="例如：systemctl status v2node --no-pager    （Ctrl+Enter 执行）"
              style={{ fontFamily: 'monospace' }}
              maxLength={8000}
              showCount
            />
            <Space wrap>
              <Button
                type="primary"
                loading={execRunning}
                disabled={!execCommand.trim()}
                onClick={() => void runExec()}
              >
                执行
              </Button>
              <span>超时</span>
              <InputNumber
                min={1}
                max={300}
                value={execTimeout}
                onChange={(v) => setExecTimeout(Number(v) || 30)}
                addonAfter="秒"
              />
            </Space>
            {execError && <Alert type="error" showIcon message={execError} />}
            {execResult && (
              <Space direction="vertical" style={{ width: '100%' }} size={8}>
                <Space wrap>
                  {execResult.timed_out ? (
                    <Tag color="orange">超时，已尝试终止</Tag>
                  ) : (
                    <Tag color={execResult.exit_status === 0 ? 'green' : 'red'}>
                      退出码 {execResult.exit_status ?? '-'}
                    </Tag>
                  )}
                  <Typography.Text type="secondary">耗时 {execResult.duration_ms} ms</Typography.Text>
                  {execResult.truncated && (
                    <Tag color="gold">输出过长，仅显示前 64KB</Tag>
                  )}
                </Space>
                {execResult.stdout && (
                  <div>
                    <Typography.Text type="secondary">标准输出</Typography.Text>
                    <pre style={{ margin: 0, padding: 12, maxHeight: 360, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all', background: 'rgba(128,128,128,0.12)', borderRadius: 6 }}>{execResult.stdout}</pre>
                  </div>
                )}
                {execResult.stderr && (
                  <div>
                    <Typography.Text type="danger">标准错误</Typography.Text>
                    <pre style={{ margin: 0, padding: 12, maxHeight: 360, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all', background: 'rgba(255,77,79,0.10)', borderRadius: 6 }}>{execResult.stderr}</pre>
                  </div>
                )}
                {!execResult.stdout && !execResult.stderr && !execResult.timed_out && (
                  <Typography.Text type="secondary">（没有输出）</Typography.Text>
                )}
              </Space>
            )}
          </Space>
        </Card>
      )}

      <Card title="最近操作">
        <Table<OperationLog>
          rowKey="id"
          size="small"
          dataSource={recentOperations}
          scroll={{ x: 700 }}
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
    </PageContainer>
  )
}
