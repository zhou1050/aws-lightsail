import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Checkbox, Input, Select, Space, Table, Tag, message } from 'antd'
import { Link } from 'react-router-dom'
import api, { getErrorMessage } from '../api/client'

type Asset = { asset_id: number; name: string; region: string; legacy_present: boolean }
type Path = { id: number; line_name: string; path_key: string; revision: number; active: boolean; asset_ids: number[] }
type Metrics = { sample_at: string } & Record<string, number | string | null>
type Binding = { node_uuid: string; status: string; metrics?: Metrics }
type Discovery = {
  version: string; nodes: { uuid: string; name: string }[]
  tasks: { id: number; name: string; target: string; method: string; interval: number }[]
  candidates: Record<number, string[]>; task_error?: string
}
type Quality = {
  status: string; reason?: string; trend?: (number | null)[]; failure_buckets?: number[]
  observed_availability?: number; sample_p95?: number; sample_median?: number; sample_jitter?: number
  sample_max?: number; covered_buckets?: number; expected_buckets?: number; failed_samples?: number
  method?: string; interval?: number; start?: string; end?: string; last_sample?: string
  failure_start?: string; failure_end?: string; failure_observed_seconds?: number; last_recovery?: string
}
const reasons: Record<string, string> = {
  unmapped: '尚未绑定探测任务', mapping_changed: '源绑定、目标地址或探测任务已变化',
  no_samples: '时间窗口内无可用样本', access_denied: 'Komari 拒绝访问',
  upstream_unavailable: 'Komari 暂不可用', upstream_rejected: 'Komari 拒绝请求',
}
const fmt = (value: number | undefined | null, unit = '') => value == null ? '—' : value.toFixed(1) + unit
const time = (value?: string) => value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '—'
function usage(used: unknown, total: unknown) {
  return typeof used === 'number' && typeof total === 'number' && total > 0 ? fmt(100 * used / total, '%') : '—'
}
const rate = (value: unknown) => typeof value === 'number' ? fmt(value / 1024, ' KiB/s') : '—'
const gib = (value: unknown) => typeof value === 'number' ? fmt(value / 1024 ** 3, ' GiB') : '—'

function ConnectionSettings({ onSaved }: { onSaved: () => void }) {
  const [url, setUrl] = useState('')
  const [key, setKey] = useState('')
  const [savedUrl, setSavedUrl] = useState('')
  const [hasKey, setHasKey] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    void api.get('/komari/connection').then(({ data }) => {
      setUrl(data.url)
      setSavedUrl(data.url)
      setHasKey(data.has_key)
    }).catch(error => message.error(getErrorMessage(error)))
  }, [])
  async function apply(save: boolean) {
    setBusy(true)
    try {
      const body = { url, api_key: key }
      const { data } = save ? await api.put('/komari/connection', body) : await api.post('/komari/connection/test', body)
      if (save) { setSavedUrl(url.trim().replace(/\/+$/, '')); if (key.trim()) setHasKey(true); setKey(''); onSaved() }
      message.success((save ? '已保存，' : '') + '读取到 ' + data.count + ' 台设备')
    } catch (error) {
      message.error(getErrorMessage(error))
    } finally { setBusy(false) }
  }
  const changingSite = url.trim().replace(/\/+$/, '') !== savedUrl.trim().replace(/\/+$/, '')
  return <details>
    <summary>Komari 连接设置</summary>
    <Space wrap size={6}>
      <Input aria-label="Komari 站点地址" placeholder="https://komari.example.com" value={url} disabled={busy} onChange={e => { setUrl(e.target.value); setKey('') }} />
      <Input.Password aria-label="Komari API Key" disabled={busy} placeholder={hasKey && !changingSite ? '已配置，留空保留' : '管理员 API Key'} value={key} onChange={e => setKey(e.target.value)} />
      <Button disabled={!url.trim() || (changingSite && !key.trim()) || busy} onClick={() => void apply(false)}>测试连接</Button>
      <Button type="primary" disabled={!url.trim() || (changingSite && !key.trim()) || busy} onClick={() => void apply(true)}>测试并保存</Button>
    </Space>
    <div>使用公网 HTTPS 地址。更换站点时需重新填写 API Key。</div>
  </details>
}

export default function KomariPage() {
  const [assets, setAssets] = useState<Asset[]>([])
  const [paths, setPaths] = useState<Path[]>([])
  const [bindings, setBindings] = useState<Record<number, Binding>>({})
  const [data, setData] = useState<Discovery>()
  const [assetId, setAssetId] = useState<number>()
  const [node, setNode] = useState<string>()
  const [pathId, setPathId] = useState<number | undefined>(() => Number(new URLSearchParams(window.location.search).get('path')) || undefined)
  const [pair, setPair] = useState<string>()
  const [taskId, setTaskId] = useState<number>()
  const [history, setHistory] = useState(false)
  const [quality, setQuality] = useState<Quality>()
  const [busy, setBusy] = useState(false)
  const [warning, setWarning] = useState('')
  const [jobId, setJobId] = useState<number>()
  const [samples, setSamples] = useState<Record<string, Omit<Binding, 'node_uuid'>>>({})
  const [selected, setSelected] = useState<string[]>([])
  const [progress, setProgress] = useState<{ done: number; total: number; failed: number }>()
  const [failedNodes, setFailedNodes] = useState<string[]>([])
  const batch = useRef<AbortController>()
  useEffect(() => () => batch.current?.abort(), [])
  async function readNodes(ids: string[]) {
    if (batch.current || !ids.length) return
    const controller = new AbortController()
    batch.current = controller
    const pending = [...new Set(ids)]
    const total = pending.length
    let done = 0
    const failed: string[] = []
    setFailedNodes([])
    setProgress({ done, total, failed: 0 })
    async function worker() {
      while (pending.length && !controller.signal.aborted) {
        const uuid = pending.shift()!
        try {
          const { data: sample } = await api.get<Omit<Binding, 'node_uuid'>>('/komari/nodes/' + uuid + '/latest',
            { signal: controller.signal })
          if (!controller.signal.aborted) setSamples(current => ({ ...current, [uuid]: sample }))
        } catch {
          if (!controller.signal.aborted) failed.push(uuid)
        } finally {
          done++
          if (!controller.signal.aborted) setProgress({ done, total, failed: failed.length })
        }
      }
    }
    try {
      await Promise.all(Array.from({ length: Math.min(3, total) }, worker))
      if (!controller.signal.aborted) {
        setFailedNodes(failed)
        if (failed.length) message.warning('读取失败 ' + failed.length + ' 台，可重试')
        else message.success('已读取 ' + total + ' 台主机')
      }
    } finally {
      batch.current = undefined
    }
  }
  const reading = !!progress && progress.done < progress.total
  const names = new Map(assets.map(asset => [asset.asset_id, asset.name]))
  const name = (id: number) => names.get(id) || '#' + id
  const path = paths.find(item => item.id === pathId)
  const pairs = path?.asset_ids.slice(1).map((target, index) => [path.asset_ids[index], target]) || []
  const direct = path && path.asset_ids.length > 2 ? [[path.asset_ids[0], path.asset_ids[path.asset_ids.length - 1]]] : []
  const options = [...pairs, ...direct].flatMap(([source, target], index) =>
    [[source, target], [target, source]].map(([a, b]) => ({
      value: a + ':' + b, label: name(a) + ' → ' + name(b) + (index >= pairs.length ? '（端到端实测）' : ''),
    })))

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setWarning('')
    try { await action() }
    catch (error) { setWarning(getErrorMessage(error)) }
    finally { setBusy(false) }
  }
  async function local() {
    const { data } = await api.get<{ assets: Asset[]; paths: Path[] }>('/assets')
    setAssets(data.assets)
    setPaths(data.paths)
    const result = await api.get<Record<number, Binding>>('/komari/bindings')
    setBindings(result.data)
  }
  async function loadMonitoring() {
    await local()
    setData((await api.get<Discovery>('/komari/discovery')).data)
  }
  useEffect(() => { void run(loadMonitoring) }, [])
  async function loadQuality() {
    const [source_id, target_id] = pair!.split(':').map(Number)
    const { data } = await api.get<Quality>('/komari/paths/' + pathId + '/edge', { params: { source_id, target_id } })
    setQuality(data)
  }
  async function refresh(ids: number[]) {
    const key = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('')
    const { data } = await api.post<{ id: number }>('/tasks', { kind: 'komari_refresh', request_key: key, target_ids: ids })
    setJobId(data.id)
  }
  const assetsByNode = new Map(assets.flatMap(asset => {
    const binding = bindings[asset.asset_id]
    return binding ? [[binding.node_uuid, asset] as const] : []
  }))
  const monitorNodes = new Map((data?.nodes ?? []).map(node => [node.uuid, node]))
  for (const [uuid, asset] of assetsByNode) {
    if (!monitorNodes.has(uuid)) monitorNodes.set(uuid, { uuid, name: asset.name })
  }
  const selectedCandidates = assetId == null ? [] : data?.candidates[assetId] || []
  const max = Math.max(1, quality?.sample_max || 0)
  const failedBuckets = new Set(quality?.failure_buckets)
  const covered = quality?.expected_buckets ? (quality.covered_buckets || 0) / quality.expected_buckets : undefined

  return <Space direction="vertical" style={{ width: '100%' }}>
    <h2>监控与线路质量</h2>
    <ConnectionSettings onSaved={() => {
      setData(undefined)
      setQuality(undefined)
      setNode(undefined)
      setBindings({})
      batch.current?.abort()
      setProgress(undefined)
      setSelected([])
      setFailedNodes([])
      setSamples({})
      void run(loadMonitoring)
    }} />
    {warning && <Alert type="warning" message={warning} />}
    <Space wrap>
      <Button loading={busy} onClick={() => void run(async () => { setData((await api.get<Discovery>('/komari/discovery')).data) })}>检查 Komari 连接</Button>
      {data && <Tag>Komari {data.version} · {data.nodes.length} 个可见节点</Tag>}
      {data?.task_error && <Tag color="warning">探测任务暂不可读</Tag>}
      <Button loading={busy} onClick={() => void run(local)}>读取已保存指标</Button>
      {jobId && <Link to={'/tasks?id=' + jobId}>查看刷新进度</Link>}
    </Space>
    <Space wrap>
      <Select disabled={busy} showSearch optionFilterProp="label" placeholder="选择资产" style={{ width: 225 }} value={assetId}
        onChange={id => { setAssetId(id); setNode(undefined) }}
        options={assets.filter(asset => asset.legacy_present).map(asset => ({ value: asset.asset_id, label: asset.name + ' · ' + asset.region }))} />
      <Select disabled={busy} showSearch optionFilterProp="label" placeholder="选择 Komari 节点" style={{ width: 260 }} value={node} onChange={setNode}
        options={data?.nodes.map(n => ({ value: n.uuid, label: n.name + ' · ' + n.uuid.slice(0, 8) + (selectedCandidates.includes(n.uuid) ? '（同名候选）' : '') })) || []} />
      <Button disabled={!assetId || !node} loading={busy} onClick={() => void run(async () => {
        await api.put('/komari/bindings/' + assetId, { node_uuid: node })
        await local()
        message.success('关联已保存')
      })}>确认关联</Button>
      <Button disabled={!assetId || !bindings[assetId]} loading={busy} onClick={() => void run(() => refresh([assetId!]))}>后台刷新所选主机</Button>
    </Space>
    <Space wrap size={6}>
      <Button size="small" type="primary" disabled={busy || reading || !selected.length}
        onClick={() => void readNodes(selected)}>读取所选（{selected.length}）</Button>
      <Button size="small" disabled={busy || reading || !monitorNodes.size}
        onClick={() => void readNodes([...monitorNodes.keys()])}>读取全部（{monitorNodes.size}）</Button>
      {!!failedNodes.length && <Button size="small" disabled={busy || reading}
        onClick={() => void readNodes(failedNodes.filter(uuid => monitorNodes.has(uuid)))}>重试失败（{failedNodes.length}）</Button>}
      {progress && <span>已处理 {progress.done} / {progress.total} 台{progress.failed > 0 && ' · 失败 ' + progress.failed + ' 台'}</span>}
    </Space>
    <Table size="small" scroll={{ x: 1200 }} rowKey="uuid"
      rowSelection={{ selectedRowKeys: selected, preserveSelectedRowKeys: true, onChange: keys => setSelected(keys.map(String)) }}
      locale={{ emptyText: busy ? '正在读取 Komari 设备…' : warning || '尚未读取到 Komari 设备，请检查连接' }}
      dataSource={[...monitorNodes.values()].map(n => {
        const asset = assetsByNode.get(n.uuid)
        const sample = samples[n.uuid] ?? (asset ? bindings[asset.asset_id] : undefined)
        return { ...n, asset, sample }
      })} columns={[
      { title: 'Komari 主机', dataIndex: 'name', width: 190, ellipsis: true },
      { title: '资产关联', width: 145, render: (_, row) => row.asset
        ? <Tag color="success">{row.asset.name}</Tag> : <Tag>未关联</Tag> },
      { title: '上报', width: 180, render: (_, { sample }) => <Tag color={sample?.status === 'recent' ? 'success' : sample?.status === 'stale' ? 'warning' : undefined}>
        {!sample ? '未读取指标' : sample.status === 'recent' ? '近期上报' : sample.status === 'stale' ? '数据过期' : '无报告'}
        {sample?.metrics?.sample_at && ' · ' + time(sample.metrics.sample_at)}
      </Tag> },
      { title: 'CPU', width: 65, render: (_, { sample }) => fmt(sample?.metrics?.cpu_pct as number | undefined, '%') },
      { title: '内存', width: 70, render: (_, { sample }) => usage(sample?.metrics?.ram_used, sample?.metrics?.ram_total) },
      { title: '磁盘', width: 70, render: (_, { sample }) => usage(sample?.metrics?.disk_used, sample?.metrics?.disk_total) },
      { title: '上行 / 下行速率', width: 150, render: (_, { sample }) => rate(sample?.metrics?.upload_rate) + ' / ' + rate(sample?.metrics?.download_rate) },
      { title: '累计上行 / 下行', width: 150, render: (_, { sample }) => gib(sample?.metrics?.upload_total) + ' / ' + gib(sample?.metrics?.download_total) },
      { title: '操作', width: 90, render: (_, row) => <Button size="small" disabled={busy || reading}
          onClick={() => void readNodes([row.uuid])}>读取指标</Button> },
    ]} />
    <h3>过去 24 小时线路质量</h3>
    {!paths.length && <Alert type="info" message="请先在「资产与线路」登记路径，再关联 Komari 探测任务。" />}
    <Space wrap>
      <Select disabled={busy} placeholder="选择线路路径" style={{ width: 260 }} value={pathId} onChange={id => {
        setPathId(id); setPair(undefined); setTaskId(undefined); setQuality(undefined)
      }} options={paths.map(p => ({ value: p.id, label: p.line_name + ' / ' + p.path_key + ' · v' + p.revision + (p.active ? '' : '（历史）') }))} />
      <Select disabled={busy} placeholder="选择方向或端到端" style={{ width: 260 }} value={pair} onChange={value => {
        setPair(value); setTaskId(undefined); setQuality(undefined); setHistory(false)
      }} options={options} />
      <Button disabled={!pair} loading={busy} onClick={() => void run(loadQuality)}>查询质量</Button>
    </Space>
    {pair && <Space wrap>
      <Select disabled={busy} placeholder="关联已有 Komari 探测任务" style={{ width: 310 }} value={taskId} onChange={setTaskId}
        options={data?.tasks.map(t => ({ value: t.id, label: '#' + t.id + ' ' + t.name + ' · ' + t.target })) || []} />
      <Checkbox disabled={busy} checked={history} onChange={e => setHistory(e.target.checked)}>已核对过去 24 小时任务目标一致</Checkbox>
      <Button disabled={!taskId || !path?.active} loading={busy} onClick={() => void run(async () => {
        const [source_id, target_id] = pair.split(':').map(Number)
        await api.put('/komari/paths/' + pathId + '/edge', { source_id, target_id, task_id: taskId, confirmed_history: history })
        await loadQuality()
      })}>保存设备对</Button>
    </Space>}
    {quality && <Alert type={quality.status === 'sampled' && (covered ?? 0) >= .8 ? 'info' : 'warning'}
      message={quality.status === 'sampled' ? 'Komari 可见样本 · ' + quality.method : reasons[quality.reason || ''] || '暂无覆盖'}
      description={quality.trend && <Space direction="vertical" style={{ width: '100%' }}>
        <span>{time(quality.start)} 至 {time(quality.end)} 北京时间</span>
        <Space wrap>
          <span>覆盖 {quality.covered_buckets} / {quality.expected_buckets} 个时段</span>
          <span>样本 P95 {fmt(quality.sample_p95, ' ms')}</span>
          <span>中位 {fmt(quality.sample_median, ' ms')}</span>
          <span>样本抖动 {fmt(quality.sample_jitter, ' ms')}</span>
          <span>失败样本 {quality.failed_samples}</span>
          <span>样本可用率 {fmt(quality.observed_availability == null ? null : 100 * quality.observed_availability, '%')}</span>
          <span>精确丢包率 —</span>
        </Space>
        <div aria-label="每五分钟的可见延迟样本" style={{ display: 'flex', alignItems: 'end', height: 48, gap: 1 }}>
          {quality.trend.map((v, i) => <span key={i} title={v == null ? failedBuckets.has(i) ? '探测失败' : '无数据' : v + ' ms'}
            style={{ flex: 1, minWidth: 1, height: v == null ? 3 : Math.max(3, 45 * v / max), background: failedBuckets.has(i) ? '#ff4d4f' : v == null ? '#d9d9d9' : '#1677ff' }} />)}
        </div>
        <span>最近采样 {time(quality.last_sample)} · 最近异常 {time(quality.failure_start)} 至 {time(quality.failure_end)}（观察跨度 {fmt(quality.failure_observed_seconds, ' 秒')}） · 最近观察到恢复 {time(quality.last_recovery)}</span>
      </Space>} />}
  </Space>
}
