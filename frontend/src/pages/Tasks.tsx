import { WingTasks } from './WingReports'
import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Pagination, Select, Space, Table, Tag, message } from 'antd'
import { useSearchParams } from 'react-router-dom'
import api, { getErrorMessage } from '../api/client'

const kinds = { diagnose: 'SSH 巡检', program_scan: '程序识别', maintenance_check: '维护预检', asset_report: '资产核对报表', asset_sync: '同步资产档案', komari_refresh: '刷新 Komari 指标' }
const states: Record<string, string> = {
  scheduled: '等待预约窗口', queued: '排队', running: '运行中', succeeded: '成功', failed: '失败', cancelled: '已取消', unknown: '结果未知',
}
const codes: Record<string, string> = {
  window_expired: '已错过预约窗口',
  maintenance_unavailable: '无法读取维护预检结果',
  lease_expired: '执行进程失联', busy: '目标或数据库繁忙', ssh_check_failed: 'SSH 巡检失败',
  permission_revoked: '权限失效', target_missing: '目标已移除', cancelled_before_start: '启动前取消',
  execution_unconfirmed: '执行结果未确认',
}
const summaries: Record<string, string> = {
  template_version: '模板版本', clock_sync: '时钟已同步', disk_available_kib: '可用磁盘 KiB',
  disk_low: '磁盘空间不足', memory_available_kib: '可用内存 KiB', bbr: 'BBR 已启用',
  package_audit_clean: '软件包审计无异常', journal_bytes: 'journal 字节',
  logrotate_rotations: '全局轮转份数', logrotate_readable: 'logrotate 配置可读', monitor_bound: '已有监控关联', days_until_expiry: '距到期天数',
  metrics_received: '收到指标', added: '新增资产', services: '服务数', certificates: '证书数', alerts: '异常数', legacy_present: '旧档案存在', aws: 'AWS',
}
type Kind = keyof typeof kinds
type Job = { id: number; kind: Kind; total: number; counts: Record<string, number>; cancelled: boolean; created_at: string; retry_of?: number }
type Item = { id: number; target_id: number; state: string; code?: string; result?: Record<string, number | boolean>; retryable: boolean }
type Detail = Job & { items: Item[]; opens_at?: string; closes_at?: string }
type Option = { label: string; value: number }
const requestKey = () => Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('')
const count = (job: Job, state: string) => job.counts[state] ?? 0

export default function TasksPage() {
  const [opens, setOpens] = useState('')
  const [closes, setCloses] = useState('')
  const [params, setParams] = useSearchParams()
  const selected = Number(params.get('id')) || 0
  const [jobs, setJobs] = useState<Job[]>([])
  const [detail, setDetail] = useState<Detail>()
  const [page, setPage] = useState(1)
  const [kind, setKind] = useState<Kind>('diagnose')
  const [targets, setTargets] = useState<number[]>([])
  const [profiles, setProfiles] = useState<Map<number, string>>(new Map())
  const [options, setOptions] = useState<Option[]>([])
  const [busy, setBusy] = useState(false)
  const [warning, setWarning] = useState('')
  const intent = useRef<{ signature: string; key: string }>()
  const activeWrite = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    setOptions([])
    setTargets([])
    if (kind !== 'asset_sync') {
      const path = ['diagnose', 'program_scan', 'maintenance_check'].includes(kind) ? '/server-ops' : '/assets'
      const requestOptions = { signal: controller.signal }
      void Promise.all([api.get(path, requestOptions),
        kind === 'komari_refresh' ? api.get('/komari/bindings', requestOptions) : undefined])
        .then(([{ data }, bindings]) => {
        const rows = ['diagnose', 'program_scan', 'maintenance_check'].includes(kind) ? data : bindings ? data.assets.filter(
          (row: { asset_id: number }) => row.asset_id in bindings.data) : data.assets
        if (path === '/server-ops') {
          setProfiles(new Map(rows.map((row: { id: number; name: string; region: string }) =>
            [row.id, row.name + ' · ' + row.region])))
        }
        setOptions(rows.map((row: { id: number; asset_id: number; name: string; region: string }) =>
          ({ label: row.name + ' · ' + row.region, value: ['diagnose', 'program_scan', 'maintenance_check'].includes(kind) ? row.id : row.asset_id })))
      }).catch(error => { if (!controller.signal.aborted) message.error(getErrorMessage(error)) })
    }
    return () => controller.abort()
  }, [kind])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    const poll = async () => {
      const options = { signal: controller.signal }
      try {
        const [list, job] = await Promise.allSettled([
          api.get<Job[]>('/tasks', options),
          selected ? api.get<Detail>('/tasks/' + selected, { ...options, params: { page } }) : undefined,
        ])
        if (!controller.signal.aborted) {
          if (list.status === 'fulfilled') setJobs(list.value.data)
          if (job.status === 'fulfilled') setDetail(job.value?.data)
          setWarning([list, job].flatMap(result => result.status === 'rejected' ? [getErrorMessage(result.reason)] : []).join(' · '))
        }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 2000)
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [selected, page])

  function open(id: number) {
    setPage(1)
    setParams({ id: String(id) })
  }
  async function submit(action: 'new' | 'retry' | 'cancel') {
    if (activeWrite.current) return
    activeWrite.current = true
    setBusy(true)
    const snapshot = [...targets].sort((a, b) => a - b)
    const signature = JSON.stringify(action === 'new' ? [kind, snapshot, opens, closes] : [action, selected])
    if (intent.current?.signature !== signature) intent.current = { signature, key: requestKey() }
    try {
      const body = { request_key: intent.current.key }
      const windowFields = action === 'new' && kind === 'maintenance_check' && (opens || closes)
        ? { opens_at: opens ? new Date(opens).toISOString() : null, closes_at: closes ? new Date(closes).toISOString() : null }
        : {}
      const { data } = action === 'new'
        ? await api.post<{ id: number }>('/tasks', { ...body, ...windowFields, kind, target_ids: snapshot })
        : await api.post<{ id: number }>('/tasks/' + selected + '/' + action, body)
      intent.current = undefined
      open(data.id)
    } catch (error) { message.error(getErrorMessage(error)) }
    finally { activeWrite.current = false; setBusy(false) }
  }
  async function exportJob() {
    try {
      const { data } = await api.get('/tasks/' + selected + '/export', { responseType: 'blob' })
      const url = URL.createObjectURL(data)
      const link = document.createElement('a')
      link.href = url
      link.download = 'task-' + selected + '.json'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (error) { message.error(getErrorMessage(error)) }
  }
  const current = detail?.id === selected ? detail : undefined
  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>任务中心</h2>
    {import.meta.env.VITE_CTYUN_ORIGIN === '/wing' && <WingTasks/>}
    <Space wrap>
      <Select value={kind} onChange={setKind} style={{ width: 150 }}
        options={Object.entries(kinds).map(([value, label]) => ({ value, label }))} />
      {kind !== 'asset_sync' && <Select mode="multiple" value={targets} onChange={setTargets} allowClear
        maxCount={500} maxTagCount="responsive" placeholder="选择目标" optionFilterProp="label" options={options} style={{ width: 360 }} />}
      {kind === 'maintenance_check' && <>
        <label>预约开始（本地时间） <input type="datetime-local" value={opens} onChange={e => setOpens(e.target.value)} /></label>
        <label>预约截止 <input type="datetime-local" value={closes} onChange={e => setCloses(e.target.value)} /></label>
      </>}
      <Button type="primary" loading={busy} disabled={kind !== 'asset_sync' && !targets.length}
        onClick={() => void submit('new')}>提交任务</Button>
    </Space>
    {warning && <Alert type="warning" message={warning} />}
    <Table size="small" rowKey="id" dataSource={jobs} scroll={{ x: 610 }} pagination={{ pageSize: 12 }} columns={[
      { title: '任务', render: (_, job) => <Button type="link" size="small" onClick={() => open(job.id)}>#{job.id} {kinds[job.kind]}</Button> },
      { title: '进度', render: (_, job) => (job.total - count(job, 'scheduled') - count(job, 'queued') - count(job, 'running')) + ' / ' + job.total },
      { title: '结果', render: (_, job) => Object.entries(job.counts).map(([state, amount]) => <Tag key={state}>{states[state]} {amount}</Tag>) },
      { title: '提交时间', render: (_, job) => new Date(job.created_at.endsWith('Z') || job.created_at.includes('+') ? job.created_at : job.created_at + 'Z').toLocaleString() },
    ]} />
    {current && <>
      <Space wrap>
        <strong>#{current.id} {kinds[current.kind]}</strong>
        {current.opens_at && current.closes_at && <span>预约 {new Date(current.opens_at).toLocaleString()} 至 {new Date(current.closes_at).toLocaleString()}</span>}
        <Button size="small" loading={busy} disabled={!(count(current, 'queued') + count(current, 'scheduled')) || current.cancelled}
          onClick={() => void submit('cancel')}>取消排队项</Button>
        <Button size="small" loading={busy} disabled={!count(current, 'failed') || !!count(current, 'scheduled') || !!count(current, 'queued') || !!count(current, 'running')}
          onClick={() => void submit('retry')}>重试可重试项</Button>
        <Button size="small" onClick={() => void exportJob()}>导出结果</Button>
      </Space>
      <Table size="small" rowKey="id" dataSource={current.items} pagination={false} scroll={{ x: 560 }} columns={[
        { title: '目标', render: (_, item) => current.kind === 'asset_sync' ? '本地资产档案' :
          ['diagnose', 'program_scan', 'maintenance_check'].includes(current.kind) && profiles.has(item.target_id)
            ? profiles.get(item.target_id) + ' · #' + item.target_id : '#' + item.target_id },
        { title: '状态', render: (_, item) => current.kind === 'diagnose' && item.state === 'succeeded'
          ? Number(item.result?.alerts) > 0 ? <Tag color="orange">巡检完成 · 有异常</Tag> : '巡检完成'
          : states[item.state] },
        { title: '详情', render: (_, item) => item.code ? codes[item.code] || item.code :
          Object.entries(item.result ?? {}).map(([key, value]) => (summaries[key] || key) + ' ' +
            (typeof value === 'boolean' ? value ? '是' : '否' : value)).join(' · ') || '—' },
      ]} />
      <Pagination size="small" current={page} pageSize={50} total={current.total} onChange={setPage} showSizeChanger={false} />
    </>}
  </Space>
}
