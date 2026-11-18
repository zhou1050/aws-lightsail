import { Alert, Button, Form, InputNumber, Modal, Radio, Space, Switch, Table, Tag } from 'antd'
import { useEffect, useState } from 'react'
import api, { getErrorMessage, type Instance } from '../api/client'
import { runBatch } from '../utils/batchCreate'
import { useAuth } from '../auth/AuthContext'

type ExportFormat = 'xlsx' | 'json'
type Action = 'start' | 'stop' | 'limit' | 'export' | 'check-ports' | 'open-ports'
type Limits = { monthly_limit_gb: number; auto_stop_on_limit: boolean }
type Result = { status: 'success' | 'warning' | 'error' | 'waiting'; detail: string }

const actions = {
  start: '批量开机',
  stop: '批量关机',
  limit: '批量设置流量门限',
  export: '导出设备信息',
  'check-ports': '批量检查端口',
  'open-ports': '批量开放端口',
}
const resultLabels = {
  success: { label: '已处理', color: 'success' },
  warning: { label: '需处理', color: 'warning' },
  error: { label: '请求失败', color: 'error' },
  waiting: { label: '等待结果', color: 'processing' },
}

function deviceInfo(row: Instance, password: string | null, passwordStatus: string) {
  const blueprint = row.blueprint_id?.toLowerCase()
  const windows = blueprint?.includes('windows') || blueprint?.startsWith('win_') ||
    row.blueprint_name?.toLowerCase().includes('windows')
  return {
    name: row.name,
    credential_id: row.credential_id,
    aws_account: row.account_label,
    region: row.region,
    availability_zone: row.availability_zone,
    public_ip: row.public_ip,
    ip_type: row.public_ip ? (row.is_static_ip ? '静态' : '动态') : null,
    private_ip: row.private_ip,
    image: row.blueprint_id,
    bundle: row.bundle_id,
    state: row.state,
    monthly_limit_gb: row.monthly_limit_gb,
    auto_stop_on_limit: row.auto_stop_on_limit,
    username: blueprint ? windows ? 'Administrator' : 'root' : null,
    password,
    password_status: passwordStatus,
  }
}

const exportColumns = [
  ['name', '实例名称', 18],
  ['credential_id', '凭证编号', 12],
  ['aws_account', 'AWS 凭证', 16],
  ['region', '地区', 20],
  ['availability_zone', '可用区', 20],
  ['public_ip', '公网 IP', 20],
  ['ip_type', '公网 IP 类型', 16],
  ['private_ip', '内网 IP', 20],
  ['image', '镜像', 23],
  ['bundle', '套餐', 19],
  ['state', '状态', 13],
  ['monthly_limit_gb', '月流量门限（GB）', 22],
  ['auto_stop_on_limit', '超限自动关机', 18],
  ['username', '登录用户名', 18],
  ['password', '登录密码', 30],
  ['password_status', '密码读取结果', 32],
] as const

async function downloadDevices(devices: ReturnType<typeof deviceInfo>[], format: ExportFormat) {
  let blob: Blob
  if (format === 'xlsx') {
    const { default: writeXlsx } = await import('write-excel-file/universal')
    const header = exportColumns.map(([, label]) => ({ value: label, fontWeight: 'bold' as const }))
    const rows = devices.map((device) => exportColumns.map(([key]) => {
      const value = device[key]
      return typeof value === 'string' ? { type: String, value } : value ?? null
    }))
    blob = await writeXlsx([header, ...rows], {
      sheet: '实例',
      stickyRowsCount: 1,
      columns: exportColumns.map(([, , width]) => ({ width })),
    }).toBlob()
  } else {
    blob = new Blob([JSON.stringify(devices, null, 2) + '\n'], { type: 'application/json;charset=utf-8' })
  }
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `nodekeeper-instances.${format}`
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export default function BatchInstanceActions({
  selected, disabled, onUpdate,
}: {
  selected: Instance[]
  disabled: boolean
  onUpdate: (instance: Instance, updates: Partial<Instance>) => void
}) {
  const { user } = useAuth()
  const [form] = Form.useForm<Limits>()
  const [exportFormat, setExportFormat] = useState<ExportFormat>('xlsx')
  const [exportError, setExportError] = useState(false)
  const [action, setAction] = useState<Action | null>(null)
  const [running, setRunning] = useState(false)
  const [results, setResults] = useState<(Result & { key: number; label: string })[]>([])
  const targets = selected.filter((row) =>
    action === 'start' ? row.state === 'stopped' : action === 'stop' || action === 'open-ports' ? row.state === 'running' : true,
  )

  useEffect(() => {
    if (!running) return
    const confirmLeave = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', confirmLeave)
    return () => window.removeEventListener('beforeunload', confirmLeave)
  }, [running])

  const close = () => {
    setAction(null)
    setResults([])
    setExportError(false)
  }

  const execute = async () => {
    if (!action || running || !targets.length) return
    const limits = action === 'limit' ? await form.validateFields().catch(() => null) : null
    if (action === 'limit' && !limits) return
    const devices: ReturnType<typeof deviceInfo>[] = []
    setResults(targets.map((row, key) => ({
      key,
      label: `${row.name} · ${row.region} · #${row.credential_id}`,
      status: 'waiting',
      detail: '',
    })))
    setRunning(true)
    try {
      await runBatch(targets, async (row): Promise<Result> => {
        const params = { credential_id: row.credential_id }
        const url = `/instances/${encodeURIComponent(row.region)}/${encodeURIComponent(row.name)}`
        if (action === 'check-ports') {
          try {
            const { data } = await api.get<{ all_open: boolean; ipv4_all_open: boolean; ipv6_all_open: boolean; checked_at: string }>(
              `${url}/firewall`, { params },
            )
            onUpdate(row, { firewall_all_open: data.all_open, firewall_checked_at: data.checked_at, firewall_error: undefined })
            return {
              status: data.all_open ? 'success' : 'warning',
              detail: data.all_open ? '全部开放' : `未全部开放（IPv4：${data.ipv4_all_open ? '全部开放' : '未全部开放'}，IPv6：${data.ipv6_all_open ? '全部开放' : '未全部开放'}）`,
            }
          } catch (reason) {
            onUpdate(row, { firewall_all_open: undefined, firewall_checked_at: undefined, firewall_error: getErrorMessage(reason) })
            throw reason
          }
        }
        if (action === 'open-ports') {
          try {
            const { data } = await api.post<{ message: string }>(`${url}/open-ports`, null, { params, timeout: 180000 })
            onUpdate(row, { firewall_all_open: true, firewall_checked_at: new Date().toISOString(), firewall_error: undefined })
            return { status: 'success', detail: data.message }
          } catch (reason) {
            onUpdate(row, { firewall_all_open: undefined, firewall_checked_at: undefined, firewall_error: getErrorMessage(reason) })
            throw reason
          }
        }
        if (action === 'limit' && limits) {
          await api.patch(`${url}/settings`, limits, { params })
          onUpdate(row, limits)
          return { status: 'success', detail: '流量门限已保存' }
        }
        if (action === 'start' || action === 'stop') {
          const { data } = await api.post<{ message: string }>(`${url}/${action}`, null, { params })
          onUpdate(row, { state: action === 'start' ? 'starting' : 'stopping' })
          return { status: 'success', detail: data.message }
        }

        let password: string | null = null
        let detail = '未记录登录密码'
        if (row.root_password_saved !== false) {
          try {
            const { data } = await api.get<{ root_password: string | null }>(`${url}/credentials`, {
              params,
              headers: { 'Cache-Control': 'no-store' },
            })
            password = data.root_password
            if (password !== null) detail = '设备和登录信息已导出'
          } catch (error) {
            detail = getErrorMessage(error, '读取登录密码失败')
          }
        }
        const info = deviceInfo(row, password, detail)
        if (!info.username && password !== null) detail = '镜像未识别，用户名留空'
        devices[targets.indexOf(row)] = { ...info, password_status: detail }
        return { status: password && info.username ? 'success' : 'warning', detail }
      }, (index, result) => {
        const outcome: Result = result.status === 'fulfilled' ? result.value : {
          status: 'error', detail: getErrorMessage(result.reason),
        }
        setResults((rows) => rows.map((row, key) => key === index ? { ...row, ...outcome } : row))
      })
      if (action === 'export') {
        try {
          await downloadDevices(devices, exportFormat)
        } catch {
          setExportError(true)
        }
      }
    } finally {
      setRunning(false)
    }
  }

  return <>
    <Space wrap>
      {user?.is_admin && <>
        <Button disabled={disabled || !selected.length} onClick={() => setAction('check-ports')}>批量检查端口</Button>
        <Button disabled={disabled || !selected.some((row) => row.state === 'running')} onClick={() => setAction('open-ports')}>批量开放端口</Button>
      </>}
      <Button disabled={disabled || !selected.some((row) => row.state === 'stopped')} onClick={() => setAction('start')}>
        批量开机
      </Button>
      <Button danger disabled={disabled || !selected.some((row) => row.state === 'running')} onClick={() => setAction('stop')}>
        批量关机
      </Button>
      <Button disabled={disabled || !selected.length} onClick={() => setAction('limit')}>
        批量设置流量门限
      </Button>
      <Button disabled={disabled || !selected.length} onClick={() => setAction('export')}>
        导出设备信息
      </Button>
    </Space>
    <Modal
      open={action !== null}
      title={action ? actions[action] : ''}
      width={results.length ? 680 : undefined}
      onCancel={close}
      onOk={results.length ? close : () => void execute()}
      okText={results.length ? '完成' : action === 'export' ? (exportFormat === 'xlsx' ? '导出 Excel' : '导出 JSON') : '确认执行'}
      okButtonProps={{ danger: action === 'stop' && !results.length, disabled: !results.length && (!targets.length || disabled) }}
      cancelText="取消"
      closable={!running}
      maskClosable={false}
      keyboard={!running}
      footer={running ? null : undefined}
    >
      {!!results.length ? <>
        {exportError && <Alert type="error" showIcon message="文件生成失败，请重新导出。" />}
        <p>已处理 {results.filter((result) => result.status !== 'waiting').length} / {results.length} 台{running ? '，请保持页面打开。' : '。'}</p>
        <Table
          size="small"
          pagination={false}
          scroll={{ y: 330 }}
          dataSource={results}
          columns={[
            { title: '实例', dataIndex: 'label' },
            { title: '结果', dataIndex: 'status', render: (status: Result['status']) =>
              <Tag color={resultLabels[status].color}>{resultLabels[status].label}</Tag> },
            { title: '详情', dataIndex: 'detail' },
          ]}
        />
      </> : <>
        <p>将处理 {targets.length} 台实例。{targets.length < selected.length
          ? `另有 ${selected.length - targets.length} 台因当前状态不匹配而跳过。` : ''}</p>
        {action === 'open-ports' && <Alert type="warning" showIcon
          message="将向任意 IPv4/IPv6 地址开放全部协议的 0–65535 端口，完成后读回验证。" />}
        {action === 'check-ports' && <Alert type="info" showIcon
          message="读取 AWS 当前公网防火墙规则，检查所有协议与 IPv4/IPv6 是否全部放行。该结果不包含服务器内部防火墙。" />}
        {action === 'limit' && <Form form={form} preserve={false} layout="vertical" initialValues={{ auto_stop_on_limit: true }}>
          <Form.Item name="monthly_limit_gb" label="每台月流量门限（GB）" rules={[
            { required: true, type: 'number', min: 1, message: '请输入至少 1 GB 的月流量门限' },
          ]}>
            <InputNumber min={1} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="auto_stop_on_limit" label="超限后自动关机" valuePropName="checked"
            extra="开启后，流量采集发现实例已超限且正在运行时会提交关机。关闭后仅告警。">
            <Switch />
          </Form.Item>
        </Form>}
        {action === 'export' && <Space direction="vertical" style={{ width: '100%' }}>
          <Radio.Group aria-label="导出格式" value={exportFormat} onChange={(event) => setExportFormat(event.target.value)}>
            <Radio.Button value="xlsx">Excel（.xlsx）</Radio.Button>
            <Radio.Button value="json">JSON</Radio.Button>
          </Radio.Group>
          <Alert type="warning" showIcon
            message="下载文件包含平台已保存的明文登录密码。"
            description="未记录或读取失败的密码会留空，文件中仍保留这台设备的信息。" />
        </Space>}
      </>}
    </Modal>
  </>
}
