import { limitSettings, type LimitInput } from '../utils/trafficLimit'
import { suggestsInteractive } from '../utils/commandMode'
import SavedScripts, { type SavedScript } from './SavedScripts'
import BatchInteractive from './BatchInteractive'
import { Alert, Button, Form, Input, InputNumber, Checkbox, Modal, Radio, Space, Switch, Table, Tag } from 'antd'
import { useEffect, useRef, useState } from 'react'
import api, { getErrorMessage, type Instance } from '../api/client'
import { runBatch } from '../utils/batchCreate'
import { useAuth } from '../auth/AuthContext'

type ExportFormat = 'xlsx' | 'json'
type Action = 'start' | 'stop' | 'reboot' | 'exec' | 'limit' | 'export' | 'check-ports' | 'open-ports' | 'password' | 'login-test'
type Limits = LimitInput
type Result = { verification?: { status: 'success' | 'error' | 'waiting'; detail: string }; status: 'success' | 'warning' | 'error' | 'waiting'; detail: string; output?: { audit_saved?: boolean; stdout: string; stderr: string; exit_status: number | null; timed_out: boolean; truncated: boolean; duration_ms: number } }

const actions = {
  start: '批量开机',
  stop: '批量关机',
  reboot: '批量重启',
  exec: '批量执行脚本 / 命令',
  limit: '批量设置流量门限',
  export: '导出设备信息',
  'check-ports': '批量检查端口',
  'open-ports': '批量开放端口',
  password: '批量修改密码',
  'login-test': '批量登录测试',
}
type PasswordValues = {
  login_mode: 'auto' | 'current' | 'aws'
  current_password?: string
  password: string
  confirm: string
  concurrency: number
  auto_verify: boolean
}
const canChangePassword = (row: Instance) => row.state === 'running' && !!row.public_ip &&
  !!row.blueprint_id && !/windows|^win_|freebsd/i.test(row.blueprint_id)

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
  selected, disabled, onUpdate, onUpdateMany,
}: {
  selected: Instance[]
  disabled: boolean
  onUpdate: (instance: Instance, updates: Partial<Instance>) => void
  onUpdateMany: (updates: { instance: Instance; changes: Partial<Instance> }[]) => void
}) {
  const { user } = useAuth()
  const [form] = Form.useForm<Limits>()
  const limitMode = Form.useWatch('limit_mode', form)
  const limitPercent = Form.useWatch('limit_percent', form)
  const limitAutoStop = Form.useWatch('auto_stop_on_limit', form)
  const [interactiveLaunch, setInteractiveLaunch] = useState<{ command: string; timeout_seconds: number; concurrency: number } | null>(null)
  const [execForm] = Form.useForm<{ command: string; timeout_seconds: number; concurrency: number }>()
  const [passwordForm] = Form.useForm<PasswordValues>()
  const loginMode = Form.useWatch('login_mode', passwordForm)
  const [loginForm] = Form.useForm<{ login_mode: 'saved' | 'current'; password?: string; concurrency: number }>()
  const testLoginMode = Form.useWatch('login_mode', loginForm)
  const [verifying, setVerifying] = useState(false)
  const executing = useRef(false)
  const passwordBatch = useRef<{ targets: Instance[]; password: string; concurrency: number } | null>(null)
  const [exportFormat, setExportFormat] = useState<ExportFormat>('xlsx')
  const [exportError, setExportError] = useState(false)
  const [action, setAction] = useState<Action | null>(null)
  const [running, setRunning] = useState(false)
  const [results, setResults] = useState<(Result & { key: number; label: string })[]>([])
  const targets = selected.filter((row) =>
    (action === 'password' || action === 'login-test' || action === 'exec') ? canChangePassword(row) && (action !== 'exec' || !!row.root_password_saved) : action === 'start' ? row.state === 'stopped' : action === 'stop' || action === 'reboot' || action === 'open-ports' ? row.state === 'running' : true,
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
    if (running || executing.current) return
    passwordBatch.current = null
    passwordForm.resetFields()
    loginForm.resetFields()
    execForm.resetFields()
    setAction(null)
    setResults([])
    setExportError(false)
  }

  const verifyBatch = async () => {
    const batch = passwordBatch.current
    if (!batch) return
    setVerifying(true)
    setResults((rows) => rows.map((row) => ({ ...row, verification: { status: 'waiting', detail: '' } })))
    try {
      await runBatch(batch.targets, async (row) => {
        const { data } = await api.post<{ message: string; password_verified: boolean }>(
          `/instances/${encodeURIComponent(row.region)}/${encodeURIComponent(row.name)}/password/verify`,
          { new_password: batch.password },
          { params: { credential_id: row.credential_id }, timeout: 60000 },
        )
        if (data.password_verified) onUpdate(row, { root_password_saved: true })
        return { status: data.password_verified ? 'success' as const : 'error' as const, detail: data.message }
      }, (index, result) => {
        const verification = result.status === 'fulfilled' ? result.value : {
          status: 'error' as const, detail: getErrorMessage(result.reason).split(batch.password).join('***'),
        }
        setResults((rows) => rows.map((row, key) => key === index ? { ...row, verification } : row))
      }, batch.concurrency)
    } finally {
      setVerifying(false)
    }
  }

  const retest = async () => {
    if (running || executing.current || !passwordBatch.current) return
    executing.current = true
    setRunning(true)
    try {
      await verifyBatch()
    } finally {
      executing.current = false
      setRunning(false)
    }
  }

  const execute = async (allowOrdinaryExecution = false) => {
    if (!action || running || executing.current || !targets.length) return
    const limits = action === 'limit' ? await form.validateFields().catch(() => null) : null
    if (action === 'limit' && !limits) return
    const passwords = action === 'password' ? await passwordForm.validateFields().catch(() => null) : null
    if (action === 'password' && !passwords) return
    const login = action === 'login-test' ? await loginForm.validateFields().catch(() => null) : null
    if (action === 'login-test' && !login) return
    const command = action === 'exec' ? await execForm.validateFields().catch(() => null) : null
    if (action === 'exec' && !command) return
    if (action === 'exec' && command && !allowOrdinaryExecution && suggestsInteractive(command.command)) {
      const choice = Modal.confirm({
        title: '这类脚本可能等待交互输入',
        content: '这只是根据命令形式给出的提示。若脚本已带齐参数、无需人工输入，可继续普通执行；若实际需要输入，将按所设超时处理。转到交互执行会保留命令和并发数。',
        okText: '转到交互执行', cancelText: '返回编辑',
        onOk: () => { setAction(null); setInteractiveLaunch({ ...command }) },
        footer: (_, { OkBtn, CancelBtn }) => <Space wrap size={[4, 4]}>
          <CancelBtn />
          <Button onClick={() => { choice.destroy(); void execute(true) }}>仍按普通方式执行</Button>
          <OkBtn />
        </Space>,
      })
      return
    }
    if (executing.current) return
    executing.current = true
    if (passwords) {
      passwordBatch.current = { targets: [...targets], password: passwords.password, concurrency: passwords.concurrency }
      passwordForm.setFieldsValue({ password: '', confirm: '', current_password: '' })
    }
    if (login) loginForm.setFieldsValue({ password: '' })
    const devices: ReturnType<typeof deviceInfo>[] = []
    setResults(targets.map((row, key) => ({
      key,
      label: `${row.name} · ${row.region} · #${row.credential_id}`,
      status: 'waiting',
      detail: '',
    })))
    setRunning(true)
    try {
      if (action === 'limit' && limits) {
        const items = targets.map((row) => ({
          credential_id: row.credential_id!, region: row.region, name: row.name,
          ...limitSettings(row, limits),
        }))
        // One local transaction per <=500 devices, no per-device AWS lookups.
        for (let offset = 0; offset < items.length; offset += 500) {
          const chunk = items.slice(offset, offset + 500)
          await api.patch('/instances/batch/traffic-limits', { items: chunk })
          onUpdateMany(chunk.map((item, index) => ({
            instance: targets[offset + index],
            changes: { monthly_limit_gb: item.monthly_limit_gb, auto_stop_on_limit: item.auto_stop_on_limit },
          })))
          const first = offset
          setResults((current) => current.map((result, index) => index >= first && index < first + chunk.length ? {
            ...result, status: 'success',
            detail: `流量门限已保存：${items[index].monthly_limit_gb} GB${limits.limit_mode === 'percent' ? `（月总量的 ${limits.limit_percent}%）` : ''} · ${items[index].auto_stop_on_limit ? '超限关机' : '仅告警'}`,
          } : result))
        }
        return
      }
      await runBatch(targets, async (row): Promise<Result> => {
        const params = { credential_id: row.credential_id }
        const url = `/instances/${encodeURIComponent(row.region)}/${encodeURIComponent(row.name)}`
        if (action === 'exec' && command) {
          const { data } = await api.post<NonNullable<Result['output']>>(`${url}/exec`,
            { command: command.command, timeout_seconds: command.timeout_seconds },
            { params, timeout: (command.timeout_seconds + 30) * 1000 })
          return { status: !data.timed_out && data.exit_status === 0 ? 'success' : 'error',
            detail: `${data.timed_out ? '执行超时，已尝试终止' : `退出码 ${data.exit_status}`} · ${data.duration_ms} ms${data.truncated ? ' · 输出已截断' : ''}${data.audit_saved === false ? ' · 操作日志暂未保存，执行结果以上述退出码为准' : ''}`,
            output: data }
        }
        if (action === 'login-test' && login) {
          const { data } = await api.post<{
            login_status: string; login_message: string; login_checked_at: string; login_checked_ip: string | null
          }>(`${url}/login-test`, {
            password: login.login_mode === 'current' ? login.password : null,
          }, { params, timeout: 60000 })
          onUpdate(row, data)
          return { status: data.login_status === 'healthy' ? 'success' : data.login_status === 'abnormal' ? 'error' : 'warning', detail: data.login_message }
        }
        if (action === 'password' && passwords) {
          const { data } = await api.post<{ message: string; password_verified: boolean }>(`${url}/password`, {
            new_password: passwords.password,
            current_password: passwords.login_mode === 'current' ? passwords.current_password : null,
            use_temporary_key: passwords.login_mode === 'aws' || (passwords.login_mode === 'auto' && !row.root_password_saved),
          }, { params, timeout: 180000 })
          onUpdate(row, { root_password_saved: true })
          return { status: data.password_verified ? 'success' : 'warning', detail: data.message }
        }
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
        if (action === 'start' || action === 'stop' || action === 'reboot') {
          const { data } = await api.post<{ message: string }>(`${url}/${action}`, null, { params })
          onUpdate(row, { state: action === 'start' ? 'starting' : action === 'reboot' ? 'pending' : 'stopping' })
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
          status: 'error', detail: passwords
            ? getErrorMessage(result.reason).split(passwords.password).join('***').split(passwords.current_password || '\u0000').join('***')
            : login?.password ? getErrorMessage(result.reason).split(login.password).join('***') : getErrorMessage(result.reason),
        }
        setResults((rows) => rows.map((row, key) => key === index ? { ...row, ...outcome } : row))
      }, command?.concurrency ?? passwords?.concurrency ?? login?.concurrency ?? 3)
      if (passwords?.auto_verify) await verifyBatch()
      if (action === 'export') {
        try {
          await downloadDevices(devices, exportFormat)
        } catch {
          setExportError(true)
        }
      }
    } catch (error) {
      const detail = action === 'limit' ? `请求结果未确认：${getErrorMessage(error)}；请刷新核对已保存的设置后再重试。` : '任务未能全部完成，请核对逐台结果后再重试。'
      setResults((current) => current.map((result) => result.status === 'waiting' ? { ...result, status: 'error', detail } : result))
    } finally {
      executing.current = false
      setRunning(false)
    }
  }

  return <>
    {user?.is_admin && <SavedScripts disabled={disabled || running || !selected.some((row) => canChangePassword(row) && row.root_password_saved)}
      onUse={(script: SavedScript) => { setResults([]); setAction('exec'); execForm.resetFields(); execForm.setFieldsValue(script) }}
      />}
    <Space wrap>
      {user?.is_admin && <>
        <BatchInteractive selected={selected} disabled={disabled} launch={interactiveLaunch} />
        <Button disabled={disabled || !selected.some((row) => canChangePassword(row) && row.root_password_saved)} onClick={() => { execForm.resetFields(); setAction('exec') }}>批量执行脚本 / 命令</Button>
        <Button disabled={disabled || !selected.some(canChangePassword)} onClick={() => {
          loginForm.resetFields()
          setAction('login-test')
        }}>批量登录测试</Button>
        <Button disabled={disabled || !selected.some(canChangePassword)} onClick={() => {
          passwordForm.resetFields()
          setAction('password')
        }}>批量修改密码</Button>
        <Button disabled={disabled || !selected.length} onClick={() => setAction('check-ports')}>批量检查端口</Button>
        <Button disabled={disabled || !selected.some((row) => row.state === 'running')} onClick={() => setAction('open-ports')}>批量开放端口</Button>
      </>}
      <Button disabled={disabled || !selected.some((row) => row.state === 'stopped')} onClick={() => setAction('start')}>
        批量开机
      </Button>
      <Button danger disabled={disabled || !selected.some((row) => row.state === 'running')} onClick={() => setAction('stop')}>
        批量关机
      </Button>
      <Button disabled={disabled || !selected.some((row) => row.state === 'running')} onClick={() => setAction('reboot')}>批量重启</Button>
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
      width={results.length ? (action === 'password' || action === 'exec' ? 1050 : 680) : undefined}
      onCancel={close}
      onOk={results.length ? close : () => void execute()}
      okText={results.length ? '完成' : action === 'export' ? (exportFormat === 'xlsx' ? '导出 Excel' : '导出 JSON') : '确认执行'}
      okButtonProps={{ danger: (action === 'stop' || action === 'reboot' || action === 'exec' || action === 'password') && !results.length, disabled: !results.length && (!targets.length || disabled) }}
      cancelText="取消"
      closable={!running}
      maskClosable={false}
      keyboard={!running}
      footer={running ? null : undefined}
    >
      {!!results.length ? <>
        {exportError && <Alert type="error" showIcon message="文件生成失败，请重新导出。" />}
        {action === 'password' && <Space direction="vertical" style={{ width: '100%', marginBottom: 12 }}>
          <Alert type="info" showIcon message="复测仅用新密码登录 Linux root，不会再次修改服务器密码。关闭弹窗后，本批新密码会从临时状态中清除。"
            description="改密失败时也可能已部分生效，请查看复测结果；登录未通过还可能是 SSH 配置或网络问题。" />
          <Button loading={verifying} disabled={running || !passwordBatch.current} onClick={() => void retest()}>重新复测新密码</Button>
          {results.some((row) => row.verification) && <span>已复测 {results.filter((row) => row.verification && row.verification.status !== 'waiting').length} / {results.length} 台</span>}
        </Space>}
        <p>已处理 {results.filter((result) => result.status !== 'waiting').length} / {results.length} 台{running ? '，请保持页面打开。' : '。'}{action === 'limit' && <span> 成功 {results.filter((result) => result.status === 'success').length} 台 · 需核对 {results.filter((result) => result.status === 'error').length} 台</span>}</p>
        <Table
          size="small"
          virtual={action === 'limit' && results.length > 50}
          pagination={false}
          scroll={{ y: 430, x: 650 }}
          expandable={action === 'exec' ? { expandedRowRender: (row) => <div>
            <b>标准输出 stdout</b><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 260, overflow: 'auto' }}>{row.output?.stdout || '（无输出）'}</pre>
            <b>错误输出 stderr</b><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 200, overflow: 'auto', color: '#cf1322' }}>{row.output?.stderr || '（无输出）'}</pre>
          </div>, rowExpandable: (row) => !!row.output } : undefined}
          dataSource={results}
          columns={[
            { title: '实例', dataIndex: 'label' },
            { title: '结果', dataIndex: 'status', render: (status: Result['status']) =>
              <Tag color={resultLabels[status].color}>{resultLabels[status].label}</Tag> },
            { title: '详情', dataIndex: 'detail' },
            ...(action === 'password' ? [{
              title: '新密码复测',
              render: (_: unknown, row: Result) => row.verification
                ? <><Tag color={row.verification.status === 'success' ? 'success' : row.verification.status === 'waiting' ? 'processing' : 'error'}>
                  {row.verification.status === 'success' ? '登录通过' : row.verification.status === 'waiting' ? '等待复测' : '登录未通过'}
                </Tag>{row.verification.detail}</> : '尚未复测',
            }] : []),
          ]}
        />
      </> : <>
        <p>将处理 {targets.length} 台实例。{targets.length < selected.length
          ? `另有 ${selected.length - targets.length} 台因当前状态或系统不适用而跳过。` : ''}</p>
        {(action === 'stop' || action === 'reboot') && <Alert type="warning" showIcon message="将对适用的已选设备提交电源操作，可能中断正在运行的服务。" />}
        {action === 'exec' && <SavedScripts onUse={(script) => execForm.setFieldsValue(script)} current={() => execForm.getFieldsValue()} />}
        {action === 'exec' && <Form form={execForm} preserve={false} layout="vertical" initialValues={{ timeout_seconds: 60, concurrency: 3 }}>
          <Alert type="warning" showIcon message="以每台设备已保存的 root 密码执行相同脚本 / 命令"
            description="此入口适用于无需输入的脚本；需要回答安装提示请使用“批量交互执行”。仅处理运行中、已保存密码且有公网 IP 的 Linux 设备。命令会直接执行；请核对已选设备和脚本。逐台完成后展开结果可查看 stdout / stderr；每路最多保留 64KB。请保持页面打开，网络失败时先核对执行情况，避免重复执行。" />
          <label style={{ display: 'block', margin: '10px 0' }}>从本地导入脚本：<input aria-label="导入 Shell 脚本" type="file" accept=".sh,.txt" onChange={async (event) => {
            const file = event.target.files?.[0]; event.target.value = ''
            if (!file) return
            if (file.size > 32000) { execForm.setFields([{ name: 'command', errors: ['脚本过大，最多 8000 字符'] }]); return }
            const text = await file.text()
            execForm.setFieldsValue({ command: text })
            void execForm.validateFields(['command']).catch(() => null)
          }} /></label>
          <Form.Item name="command" label="脚本 / 命令（多行 Shell）" rules={[{ required: true, whitespace: true, max: 8000, message: '请输入最多 8000 字符的脚本或命令' }]}>
            <Input.TextArea aria-label="批量脚本命令" rows={9} placeholder="例如：uname -a
uptime" />
          </Form.Item>
          <Form.Item name="timeout_seconds" label="每台执行超时（秒）" rules={[{ required: true, type: 'integer', min: 1, max: 300 }]}><InputNumber min={1} max={300} /></Form.Item>
          <Form.Item name="concurrency" label="并发数量" rules={[{ required: true, type: 'integer', min: 1, max: 10 }]}><InputNumber min={1} max={10} /></Form.Item>
        </Form>}
        {action === 'open-ports' && <Alert type="warning" showIcon
          message="将向任意 IPv4/IPv6 地址开放全部协议的 0–65535 端口，完成后读回验证。" />}
        {action === 'check-ports' && <Alert type="info" showIcon
          message="读取 AWS 当前公网防火墙规则，检查所有协议与 IPv4/IPv6 是否全部放行。该结果不包含服务器内部防火墙。" />}
        {action === 'login-test' && <Form form={loginForm} preserve={false} layout="vertical"
          initialValues={{ login_mode: 'saved', concurrency: 5 }}>
          <Alert type="info" showIcon style={{ marginBottom: 16 }} message="仅测试 Linux root 密码登录，不修改密码或执行命令"
            description="结果保存到实例列表。连接或认证失败标记登录异常；没有密码等无法测试的情况单独提示。再次通过后恢复正常，IP 或已保存密码变化后提示待复测。" />
          <Form.Item name="login_mode" label="测试密码来源">
            <Radio.Group><Space direction="vertical">
              <Radio value="saved">使用每台实例各自已保存的密码</Radio>
              <Radio value="current">统一填写待验证密码</Radio>
            </Space></Radio.Group>
          </Form.Item>
          {testLoginMode === 'current' && <Form.Item name="password" label="待验证密码" rules={[
            { required: true, max: 256, message: '请输入待验证密码（最多 256 位）' },
            { validator: async (_, value) => { if (value && /[\x00-\x1f\x7f]/.test(value)) throw new Error('不能包含控制字符') } },
          ]}><Input.Password autoComplete="off" /></Form.Item>}
          <Form.Item name="concurrency" label="并发数量" rules={[
            { required: true, type: 'integer', min: 1, max: 10, message: '请输入 1–10 的整数' },
          ]}><InputNumber min={1} max={10} precision={0} /></Form.Item>
          <Alert type="warning" showIcon message="需要 22 端口可达并允许 root 密码认证。Windows、FreeBSD、停机、无公网 IP 及系统未知实例会跳过。测试结果不会触发自动换 IP 或关机。" />
        </Form>}
        {action === 'password' && <Form form={passwordForm} preserve={false} layout="vertical"
          initialValues={{ login_mode: 'auto', concurrency: 5, auto_verify: true }}>
          <Alert type="warning" showIcon style={{ marginBottom: 16 }} message="给本批适用实例设置同一个新密码"
            description="仅处理运行中、有公网 IP 的 Linux 实例；跳过 Windows、FreeBSD、系统未知及停机实例。需能连接 SSH 22 端口。不会重装系统、重启或更换 IP。" />
          <Form.Item name="login_mode" label="当前登录方式">
            <Radio.Group><Space direction="vertical">
              <Radio value="auto">每台使用平台已保存的密码；未保存则使用 AWS 临时 SSH 密钥</Radio>
              <Radio value="current">统一填写当前 root 密码</Radio>
              <Radio value="aws">全部使用 AWS 临时 SSH 密钥</Radio>
            </Space></Radio.Group>
          </Form.Item>
          {loginMode === 'current' && <Form.Item name="current_password" label="当前 root 密码"
            rules={[{ required: true, message: '请输入这批实例共用的当前密码' }]}><Input.Password autoComplete="off" /></Form.Item>}
          <Form.Item name="password" label="新密码" rules={[
            { required: true, min: 8, max: 64, message: '请输入 8–64 位新密码' },
            { validator: async (_, value) => {
              if (value && (value !== value.trim() || /[\x00-\x1f\x7f]/.test(value))) throw new Error('密码不能有首尾空格或控制字符')
            } },
          ]}><Input.Password autoComplete="new-password" /></Form.Item>
          <Form.Item name="confirm" label="确认新密码" dependencies={['password']} rules={[
            { required: true, message: '请再次输入新密码' },
            { validator: async (_, value) => { if (value !== passwordForm.getFieldValue('password')) throw new Error('两次密码不一致') } },
          ]}><Input.Password autoComplete="new-password" /></Form.Item>
          <Form.Item name="concurrency" label="并发数量" rules={[
            { required: true, type: 'integer', min: 1, max: 10, message: '请输入 1–10 的整数' },
          ]}><InputNumber min={1} max={10} precision={0} /></Form.Item>
          <Form.Item name="auto_verify" valuePropName="checked"><Checkbox>全部处理结束后，再用新密码复测一次</Checkbox></Form.Item>
          <Alert type="info" showIcon message="AWS 临时密钥方式需要 lightsail:GetInstanceAccessDetails 权限；已保存密码失效时，可改选此方式。修改及复测结果会逐台展示。" />
        </Form>}
        {action === 'limit' && <Form form={form} preserve={false} layout="vertical" initialValues={{ limit_mode: 'gb', limit_percent: 90, auto_stop_on_limit: false }}>
          <Form.Item name="limit_mode" label="门限方式">
            <Radio.Group><Radio.Button value="gb">固定 GB</Radio.Button><Radio.Button value="percent">月总流量百分比</Radio.Button></Radio.Group>
          </Form.Item>
          {limitMode === 'percent' ? <>
            <Form.Item name="limit_percent" label="每台月总流量占比（%）" rules={[
              { required: true, type: 'number', min: 1, max: 100, message: '请输入 1–100 的百分比' },
              { validator: async () => { const missing = targets.filter((row) => !row.monthly_transfer_gb || !Number.isFinite(row.monthly_transfer_gb) || row.monthly_transfer_gb <= 0); if (missing.length) throw new Error(`${missing.length} 台月总流量未知，请取消选择这些设备后再设置：${missing.slice(0, 3).map((row) => row.name).join('、')}`) } },
            ]}><InputNumber min={1} max={100} precision={2} addonAfter="%" style={{ width: '100%' }} /></Form.Item>
            <Alert type="info" showIcon message="按各设备当前 AWS 月总流量分别换算为 GB 保存；套餐总量变更后需重新设置。"
              description={typeof limitPercent === 'number' && Number.isFinite(limitPercent) && limitPercent >= 1 && limitPercent <= 100 ? [...new Set(targets.map((row) => row.monthly_transfer_gb).filter((value) => typeof value === 'number' && value > 0))].map((total) => {
                const settings = limitSettings({ monthly_transfer_gb: total } as Instance, { limit_mode: 'percent', limit_percent: limitPercent, auto_stop_on_limit: false })
                return `${total} GB → ${settings.monthly_limit_gb} GB`
              }).join('；') : '填写百分比后显示换算结果'} style={{ marginBottom: 16 }} />
          </> : <Form.Item name="monthly_limit_gb" label="每台月流量门限（GB）" rules={[
            { required: true, type: 'number', min: 1, message: '请输入至少 1 GB 的月流量门限' },
          ]}>
            <InputNumber min={1} style={{ width: '100%' }} />
          </Form.Item>}
          <Form.Item name="auto_stop_on_limit" label="超限后自动关机" valuePropName="checked"
            extra="开启后，流量采集发现实例已超限且正在运行时会提交关机。关闭后仅告警。">
            <Switch />
          </Form.Item>
          {limitAutoStop && <Alert type="warning" showIcon message="保存后，已达到门限的运行中设备可能在下一次采集时关机。采集有间隔且 AWS 指标有延迟，不能保证完全避免超额费用。" />}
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
