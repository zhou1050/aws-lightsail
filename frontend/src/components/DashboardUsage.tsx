import { usePageCacheState } from '../hooks/usePageCacheState'
import { useAuth } from '../auth/AuthContext'
import InstanceIp from './InstanceIp'
import { Alert, Button, Card, Col, Collapse, Grid, List, Progress, Modal, Row, Segmented, Select, Space, Statistic, Table, Tag, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, Legend, XAxis, YAxis } from 'recharts'
import api, { type CredentialItem, type CredentialOut, type Instance, type TrafficSummary, getErrorMessage } from '../api/client'
import { formatRegion } from '../utils/regions'

interface DailyRow { name: string; region: string; credential_id: number; total_gb: number; last_synced_at: string }
interface CredentialDay { day: string; credential_id: number; account_label?: string | null; total_gb: number; in_gb: number; out_gb: number; instance_count: number }
interface Daily {
  today: string; instances: DailyRow[]; by_credential: CredentialDay[]
  days: { day: string; total_gb: number; in_gb: number; out_gb: number; instance_count: number }[]
  last_synced_at: string | null; collect_interval_minutes: number; next_collect_at?: string | null; collection_in_progress?: boolean; note: string
}
interface Credit {
  cached?: boolean; snapshot_at?: string; cost_error?: string | null
  current_month?: string; previous_month?: string
  costs?: { month: string; currency: string; net: string; before_credits: string; estimated: boolean }[] | null
  queried_at?: string; organization_role?: string; account_id?: string
  free_tier?: { remaining: string | null; currency: string | null; expires_at: string | null } | null
  balances?: { remaining: string; estimated?: string | null; currency: string; nearest_expiry: string | null }[] | null
  credit_error?: string | null; free_tier_error?: string | null; error?: string
}
const money = (value: string | number, currency: string) => {
  const amount = Number(value)
  return Number.isFinite(amount) ? `${currency} ${amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '金额未提供'
}
const riskColor = (ratio: number) => ratio >= 0.95 ? '#ff4d4f' : ratio >= 0.8 ? '#fa8c16' : '#52c41a'
const riskLabel = (ratio: number) => ratio > 1 ? '已超门限' : ratio === 1 ? '已达门限' : ratio >= 0.95 ? '高风险' : ratio >= 0.8 ? '预警' : '正常'
const key = (r: { name: string; region: string; credential_id?: number | null }) => `${r.credential_id}/${r.region}/${r.name}`
const href = (r: { name: string; region: string; credential_id?: number | null }) => `/instances/${encodeURIComponent(r.region)}/${encodeURIComponent(r.name)}?credential_id=${r.credential_id}`
const time = (value?: string | null, empty = '尚未采集') => value ? new Date(value.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(value) ? value : value + 'Z').toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : empty

export default function DashboardUsage({ instances, traffic, refreshToken }: { instances: Instance[]; traffic: TrafficSummary | null; refreshToken: number }) {
  const { user } = useAuth()
  const screens = Grid.useBreakpoint()
  const mobile = !screens.md
  const [daily, setDaily] = usePageCacheState<Daily | null>(user?.id, 'daily-traffic', null)
  const [credits, setCredits, hasCredits] = usePageCacheState<(Credit & { credential: CredentialItem })[]>(user?.id, 'billing-snapshots', [])
  const [billingId, setBillingId] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [dailyCredential, setDailyCredential] = useState<number | 'all'>('all')
  const [mode, setMode] = useState('month')
  const busy = useRef(false)
  const load = async () => {
    if (busy.current) return
    busy.current = true
    setLoading(true)
    setError('')
    try {
      await Promise.allSettled([
        api.get<Daily>('/traffic/daily').then((r) => setDaily(r.data)).catch((e) => setError(getErrorMessage(e))),
        api.get<CredentialOut>('/credentials').then(async ({ data }) => {
          const results = await Promise.all((data.items || []).map(async (credential) => {
            try {
              const response = await api.get<Credit>(`/credentials/${credential.id}/credits`)
              return { ...response.data, credential }
            } catch (reason) {
              setError('账单缓存更新失败，已保留上次数据：' + getErrorMessage(reason))
              return { credential, error: getErrorMessage(reason) }
            }
          }))
          setCredits((previous) => results.map((row) => row.error ? previous.find((old) => old.credential.id === row.credential.id) || row : row))
        }).catch((e) => setError(getErrorMessage(e))),
      ])
    } finally {
      busy.current = false
      setLoading(false)
    }
  }
  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { if (!document.hidden) void load() }, 300000)
    return () => window.clearInterval(timer)
  }, [refreshToken])

  const updateBill = (credential: CredentialItem) => {
    Modal.confirm({
      title: `更新账单 · ${credential.account_label || '凭证'} #${credential.id}`,
      content: '将查询上月、本月消费和可用额度。AWS Cost Explorer 主账单视图每次 API 请求（含分页）收费 0.01 美元。10 分钟内复用已保存结果。页面自动刷新不会查询 AWS 金额。',
      okText: '确认查询账单', cancelText: '取消',
      onOk: async () => {
        setBillingId(credential.id)
        try {
          const response = await api.post<Credit>(`/credentials/${credential.id}/billing`)
          setCredits((rows) => rows.map((r) => r.credential.id === credential.id ? { ...response.data, cached: true, credential } : r))
        } catch (reason) {
          setError(getErrorMessage(reason))
          throw reason
        } finally {
          setBillingId(null)
        }
      },
    })
  }
  const billingNow = new Date()
  const currentBillingMonth = billingNow.toISOString().slice(0, 7)
  const previousBillingMonth = new Date(Date.UTC(billingNow.getUTCFullYear(), billingNow.getUTCMonth() - 1, 1)).toISOString().slice(0, 7)
  const costCell = (credit: Credit, month?: string) => {
    if (credit.error) return credit.error
    if (credit.cost_error) return credit.cost_error
    if (!credit.cached) return '未查询，请手动更新账单'
    const rows = credit.costs?.filter((c) => c.month === month) || []
    return rows.length ? rows.map((c) => <span key={c.currency} className="dashboard-money-value">{money(c.net, c.currency)}{c.estimated ? '（估算）' : ''}
      {Number(c.net) !== Number(c.before_credits) && <Typography.Text type="secondary" className="dashboard-meta">（抵扣前 {money(c.before_credits, c.currency)}）</Typography.Text>}</span>) : '暂无该月数据，请更新账单'
  }

  const [showStopped, setShowStopped] = useState(false)
  const instanceByKey = new Map(instances.map((instance) => [key(instance), instance]))
  const currentIp = (row: { credential_id?: number | null; region: string; name: string }) => <InstanceIp instance={instanceByKey.get(key(row))} />
  const existing = new Set(instances.map(key))
  const monthRows = (traffic?.instances || []).filter((r) => existing.has(key(r)))
  const todayMap = new Map((daily?.instances || []).map((r) => [key(r), r]))
  const rankRows = monthRows.map((r) => ({
    ...r, today_gb: todayMap.get(key(r))?.total_gb ?? null,
    ratio: r.limit_gb != null && r.limit_gb > 0 ? r.total_gb / r.limit_gb : null,
    remaining: r.limit_gb != null && r.limit_gb > 0 ? r.limit_gb - r.total_gb : null,
  }))
  // Today's ranking also includes instances whose monthly sync has not completed yet.
  const monthKeys = new Set(rankRows.map(key))
  const onlyDaily = (daily?.instances || []).filter((r) => existing.has(key(r)) && !monthKeys.has(key(r)))
    .map((r) => ({ ...r, account_label: instances.find((i) => key(i) === key(r))?.account_label,
      today_gb: r.total_gb, total_gb: null, limit_gb: null, ratio: null, remaining: null }))
  const allRank = mode === 'today' ? [...rankRows, ...onlyDaily] : rankRows
  const score = (r: (typeof allRank)[number]) => mode === 'today' ? r.today_gb : mode === 'ratio' ? r.ratio : r.total_gb
  const stoppedAtLimit = (row: { name: string; region: string; credential_id?: number | null; ratio: number | null }) => row.ratio !== null && row.ratio >= 1 && instanceByKey.get(key(row))?.state === 'stopped'
  const top = [...allRank].filter((r) => score(r) !== null && (showStopped || !stoppedAtLimit(r))).sort((a, b) => (score(b) || 0) - (score(a) || 0)).slice(0, 10)
  const warnings = rankRows.filter((r) => r.ratio !== null && r.ratio >= 0.8).sort((a, b) => (b.ratio || 0) - (a.ratio || 0))
  const monthTotal = (traffic?.instances || []).reduce((sum, r) => sum + r.total_gb, 0)
  const todayRow = daily?.days.find((r) => r.day === daily.today)
  const latestMonth = (traffic?.instances || []).map((r) => r.last_synced_at).filter((t): t is string => !!t).sort().slice(-1)[0]
  const credentialDays = (daily?.by_credential || []).filter((r) => dailyCredential === 'all' || r.credential_id === dailyCredential)
  const dailyAccounts = [...new Map((daily?.by_credential || []).map((r) => [r.credential_id, r])).values()]
  const chartMap = new Map<string, Record<string, string | number>>()
  for (const row of credentialDays) {
    const point = chartMap.get(row.day) || { day: row.day }
    point['cred_' + row.credential_id] = row.total_gb
    chartMap.set(row.day, point)
  }
  const chartRows = [...chartMap.values()].sort((a, b) => String(a.day).localeCompare(String(b.day)))
  const stoppedWarnings = warnings.filter(stoppedAtLimit)
  const activeWarnings = warnings.filter((row) => !stoppedAtLimit(row))
  const columns = [
    { title: '服务器', render: (_: unknown, r: (typeof top)[number]) => <Space wrap size={[8, 0]}>
      <Link to={href(r)}>{r.name}</Link>
      <Typography.Text type="secondary" className="dashboard-meta">{r.account_label || '凭证'} #{r.credential_id} · {formatRegion(r.region)}</Typography.Text>
    </Space> },
    { title: '公网 IP', width: 150, render: (_: unknown, r: (typeof top)[number]) => <span style={{ whiteSpace: 'nowrap' }}>{currentIp(r) || '—'}</span> },
    { title: '今日 GB', render: (_: unknown, r: (typeof top)[number]) => r.today_gb ?? '未采集' },
    { title: '本月 GB', render: (_: unknown, r: (typeof top)[number]) => r.total_gb ?? '未采集' },
    { title: '月门限 GB', render: (_: unknown, r: (typeof top)[number]) => r.limit_gb ?? '未设置' },
    { title: '距门限余量 GB', render: (_: unknown, r: (typeof top)[number]) => r.remaining === null ? '-' : Number(r.remaining.toFixed(2)) },
    { title: '使用比例', render: (_: unknown, r: (typeof top)[number]) => r.ratio === null ? <Tag>未配置 / 无数据</Tag> : <Progress percent={Number((r.ratio * 100).toFixed(1))}
      status={r.ratio >= 1 ? 'exception' : r.ratio >= 0.8 ? 'active' : 'normal'} strokeColor={riskColor(r.ratio)}
      format={() => `${Number(((r.ratio || 0) * 100).toFixed(1))}%`} /> },
  ]
  const mobileRanks = (items: typeof top, empty: string) => <List
    dataSource={items} locale={{ emptyText: empty }}
    renderItem={(r) => <List.Item key={key(r)}><div className="dashboard-mobile-rank">
      <div className="dashboard-mobile-head">
        <Link to={href(r)}>{r.name}</Link>
        <Tag>{r.account_label || '凭证'} #{r.credential_id}</Tag>
        <Tag color={r.ratio === null ? undefined : r.ratio >= 0.95 ? 'error' : r.ratio >= 0.8 ? 'warning' : 'success'}>
          {r.ratio === null ? '未配置 / 无数据' : `${Number((r.ratio * 100).toFixed(1))}% · ${riskLabel(r.ratio)}`}
        </Tag>
      </div>
      <div className="dashboard-inline-details">
        <span>公网 IP：{currentIp(r) || '—'}</span>
        <span>今日 <b>{r.today_gb ?? '未采集'}</b> GB</span>
        <span>本月 <b>{r.total_gb ?? '未采集'}</b> GB</span>
        <span>门限 {r.limit_gb ?? '未设置'} GB</span>
        <span style={{ color: r.ratio !== null && r.ratio >= 0.8 ? riskColor(r.ratio) : undefined }}>余量 {r.remaining === null ? '-' : Number(r.remaining.toFixed(2))} GB</span>
      </div>
      {r.ratio !== null && <Progress percent={Number((r.ratio * 100).toFixed(1))} strokeWidth={4}
        status={r.ratio >= 1 ? 'exception' : 'normal'} strokeColor={riskColor(r.ratio)} showInfo={false} />}
    </div></List.Item>}
  />

  return <Space className="dashboard-sections" direction="vertical" size={8} style={{ width: '100%' }}>
    <Card size="small">
      <Space wrap size={[16, 4]} style={{ fontSize: 12 }}>
        <Tag color={daily?.collection_in_progress ? 'processing' : 'blue'}>{daily?.collection_in_progress ? '正在采集' : '5 分钟自动更新'}</Tag>
        <Typography.Text type="secondary">北京时间日 / UTC 月 · AWS 指标有延迟</Typography.Text>
        <Typography.Text type="secondary">最近采集 {time(daily?.last_synced_at || latestMonth)}</Typography.Text>
        <Typography.Text type="secondary">下次 {time(daily?.next_collect_at)}</Typography.Text>
      </Space>
    </Card>
    {error && <Alert type="error" showIcon message={error} />}
    <Card size="small">
      <Space wrap size={[24, 8]}>
        <span>今日流量 GB <Typography.Text strong>{todayRow ? todayRow.total_gb.toFixed(2) : '未采集'}</Typography.Text>
          <Typography.Text type="secondary">（{todayRow?.instance_count ?? 0} 台）</Typography.Text></span>
        <span>本月流量 GB <Typography.Text strong>{monthTotal.toFixed(2)}</Typography.Text></span>
        <span>80% 预警 <Typography.Text strong style={{ color: warnings.some((r) => (r.ratio || 0) >= 0.95) ? '#cf1322' : warnings.length ? '#d46b08' : '#3f8600' }}>{warnings.length} 台</Typography.Text></span>
        <span>运行占比 <Typography.Text strong>{instances.length ? (instances.filter((i) => i.state === 'running').length / instances.length * 100).toFixed(1) : '0.0'}%</Typography.Text></span>
      </Space>
    </Card>
    <Card title="流量门限 80% 预警">
      <Space wrap style={{ marginBottom: 12 }}>
        <Tag color="success">低于 80% 正常</Tag><Tag color="warning">80% 起预警</Tag>
        <Tag color="error">95% 起高风险</Tag><Tag>未配置 / 无数据</Tag>
      </Space>
      <Typography.Paragraph type="secondary">按平台自设月门限判断，80% 预警、95% 加强提醒；站外通知沿用“面板与集成”中配置的通知渠道。同一月同一级通知不重复发送。</Typography.Paragraph>
      {mobile ? mobileRanks(activeWarnings, '暂无达到 80% 门限的实例') : <Table size="small" rowKey={key} dataSource={activeWarnings} columns={columns} pagination={{ pageSize: 10, hideOnSinglePage: true }} scroll={{ x: 1050 }}
        locale={{ emptyText: '暂无已采集且达到 80% 门限的现有实例' }} />}
      {!!stoppedWarnings.length && <Collapse size="small" ghost style={{ marginTop: 4 }}
        items={[{ key: 'stopped', label: `已达门限且已停机（${stoppedWarnings.length} 台）`,
          children: mobile ? mobileRanks(stoppedWarnings, '暂无') : <Table size="small" rowKey={key} dataSource={stoppedWarnings} columns={columns} pagination={{ pageSize: 10, hideOnSinglePage: true }} scroll={{ x: 1050 }} /> }]} />}
    </Card>
    <Card title="单服务器流量 Top 10" extra={<Button size="small" type="link" onClick={() => setShowStopped(!showStopped)}>{showStopped ? '隐藏已达门限停机设备' : '包含已达门限停机设备'}</Button>}>
      <Segmented block aria-label="Top 10 排序" style={{ marginBottom: 16 }} value={mode} onChange={(v) => setMode(String(v))}
        options={[{ value: 'month', label: '本月用量' }, { value: 'today', label: '今日用量' }, { value: 'ratio', label: '门限占比' }]} />
      {mobile ? mobileRanks(top, '暂无已采集流量') : <Table size="small" rowKey={key} dataSource={top} columns={columns} pagination={false} scroll={{ x: 1050 }}
        locale={{ emptyText: '暂无已采集流量' }} />}
    </Card>
    <Card title="近 7 天每日流量 · 按凭证（北京时间）">
      <Space wrap style={{ marginBottom: 12, width: '100%' }}>
        <Typography.Text>查看凭证</Typography.Text>
        <Select aria-label="每日流量凭证" value={dailyCredential} style={{ minWidth: 180, maxWidth: '100%' }}
          onChange={setDailyCredential} options={[{ value: 'all', label: '全部凭证' },
            ...dailyAccounts.map((c) => ({ value: c.credential_id, label: `${c.account_label || '凭证'} #${c.credential_id}` }))]} />
      </Space>
      <Typography.Paragraph type="secondary">每天按各 AWS 凭证分别统计；已绑定子账户单独展示。指标有延迟，未采集的日期和账户不补零。</Typography.Paragraph>
      <div className="dashboard-daily-grid"><div>
      {chartRows.length ? <div className="dashboard-chart" style={{ height: 200, width: '100%', minWidth: 0 }}><ResponsiveContainer width="100%" height="100%">
        <BarChart data={chartRows}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" tickFormatter={(v: string) => v.slice(5)} />
          <YAxis width={75} unit=" GB" /><Tooltip /><Legend />
          {dailyAccounts.filter((c) => dailyCredential === 'all' || c.credential_id === dailyCredential).map((c) =>
            <Bar key={c.credential_id} dataKey={'cred_' + c.credential_id} name={`${c.account_label || '凭证'} #${c.credential_id} GB`}
              fill={['#1677ff', '#52c41a', '#fa8c16', '#722ed1'][dailyAccounts.findIndex((item) => item.credential_id === c.credential_id) % 4]} />)}
        </BarChart>
      </ResponsiveContainer></div> : <Typography.Text type="secondary">等待后台采集；未采集日期不补零。</Typography.Text>}
      </div><div>
      {mobile ? <List dataSource={credentialDays} locale={{ emptyText: '暂无已采集每日用量' }}
        renderItem={(r) => <List.Item key={`${r.day}/${r.credential_id}`}><div>
          <div className="dashboard-mobile-head"><Typography.Text strong>{r.day}</Typography.Text>
            <Tag>{r.account_label || '凭证'} #{r.credential_id}</Tag><Typography.Text strong>合计 {r.total_gb} GB</Typography.Text></div>
          <Typography.Text type="secondary" className="dashboard-meta">入站 {r.in_gb} GB · 出站 {r.out_gb} GB · {r.instance_count} 台</Typography.Text>
        </div></List.Item>} /> : <Table size="small" rowKey={(r) => `${r.day}/${r.credential_id}`} dataSource={credentialDays} pagination={{ pageSize: 14, hideOnSinglePage: true }} scroll={{ x: 650 }} columns={[
        { title: '日期', dataIndex: 'day' },
        { title: 'AWS 凭证', render: (_, r) => `${r.account_label || '凭证'} #${r.credential_id}` },
        { title: '入站 GB', dataIndex: 'in_gb' }, { title: '出站 GB', dataIndex: 'out_gb' },
        { title: '合计 GB', dataIndex: 'total_gb' }, { title: '已采集实例数', dataIndex: 'instance_count' },
      ]} />}
      </div></div>
    </Card>
    <Card title="AWS 账户账单与余额（含已绑定子账户）">
      <div className="dashboard-billing-tools">
      <Button size="small" loading={loading && !hasCredits} onClick={() => void load()}>读取已保存账单</Button>
      <details className="dashboard-note"><summary>金额仅手动更新 · API 每次 $0.01（含分页） · 查看说明</summary>
      <Alert type="info" showIcon message="金额仅在手动更新账单时向 AWS 查询，结果持久保存；页面刷新和 5 分钟轮询只读保存值。"
        description="Cost Explorer 主账单视图每次请求（含分页）收费 0.01 美元，10 分钟内复用结果。消费有延迟，显示查询月份和时间。Free Tier 与赠送金可能重叠，请勿相加。现金/预付款请到 AWS 付款页查看；子账户通常由组织管理账户结算。" />
      </details></div>
      {mobile ? <List dataSource={credits} loading={loading && !hasCredits} renderItem={(r) => <List.Item key={r.credential.id}>
        <Space direction="vertical" size={3} style={{ width: '100%', overflowWrap: 'anywhere' }}>
          <Space wrap><Typography.Text strong>{r.credential.account_label || '凭证'} #{r.credential.id}</Typography.Text>
            <Tag>{({ member: '组织子账户', management: '组织管理账户', standalone: '独立账户', unknown: '未确认' })[r.organization_role || 'unknown']}</Tag></Space>
          <div>上月消费（{previousBillingMonth}，抵扣后）：{costCell(r, previousBillingMonth)}</div>
          <div>本月消费（{currentBillingMonth}，抵扣后）：{costCell(r, currentBillingMonth)}</div>
          <div>Free Tier 余额：{r.free_tier?.remaining != null ? money(r.free_tier.remaining, r.free_tier.currency || 'USD')
            : r.error || r.free_tier_error || (!r.cached ? '未查询' : '无适用计划记录')}</div>
          <div>赠送金：{r.error || r.credit_error || (r.balances?.length ? r.balances.map((b) => <div key={b.currency}>
            账面 {money(b.remaining, b.currency)}{b.estimated != null && <div>预计剩余 {money(b.estimated, b.currency)}</div>}
          </div>) : !r.cached ? '未查询' : '未查到可用赠送金')}</div>
          <Typography.Text type="secondary">查询时间：{time(r.queried_at, '未查询')}</Typography.Text>
          <Space wrap><Button size="small" loading={billingId === r.credential.id} disabled={billingId !== null} onClick={() => updateBill(r.credential)}>更新账单</Button>
            <Typography.Link href="https://console.aws.amazon.com/billing/home#/payments" target="_blank" rel="noreferrer">现金余额 / 付款</Typography.Link></Space>
        </Space>
      </List.Item>} /> : <Table size="small" rowKey={(r) => r.credential.id} dataSource={credits} loading={loading && !hasCredits} pagination={false} scroll={{ x: 1350 }} columns={[
        { title: '凭证 / AWS 账户', render: (_, r) => <Typography.Text title={r.account_id}>{r.credential.account_label || '凭证'} #{r.credential.id}</Typography.Text> },
        { title: '账户类型', render: (_, r) => ({ member: '组织子账户', management: '组织管理账户', standalone: '独立账户', unknown: '未确认' }[r.organization_role || 'unknown']) },
        { title: `上月消费（${previousBillingMonth}）`, render: (_, r) => costCell(r, previousBillingMonth) },
        { title: `本月消费（${currentBillingMonth}）`, render: (_, r) => costCell(r, currentBillingMonth) },
        { title: 'Free Tier 余额', render: (_, r) => r.free_tier?.remaining != null ? <>{money(r.free_tier.remaining, r.free_tier.currency || 'USD')} <Typography.Text type="secondary" className="dashboard-meta">到期 {time(r.free_tier.expires_at, 'AWS 未返回到期日')}</Typography.Text></> : r.error || r.free_tier_error || (!r.cached ? '未查询' : '无适用计划记录') },
        { title: '赠送金', render: (_, r) => r.error || r.credit_error || (r.balances?.length ? r.balances.map((b) => <div key={b.currency}>账面 {money(b.remaining, b.currency)}{b.estimated != null && <div>预计剩余 {money(b.estimated, b.currency)}</div>}最近到期 {time(b.nearest_expiry, 'AWS 未返回到期日')}</div>) : !r.cached ? '未查询' : '未查到可用赠送金') },
        { title: '查询时间', render: (_, r) => time(r.queried_at, '未查询') },
        { title: '操作', render: (_, r) => <Space wrap size={[6, 0]}>
          <Button size="small" loading={billingId === r.credential.id} disabled={billingId !== null} onClick={() => updateBill(r.credential)}>更新账单</Button>
          <Typography.Link href="https://console.aws.amazon.com/billing/home#/payments" target="_blank" rel="noreferrer">现金余额 / 付款</Typography.Link>
        </Space> },
      ]} />}
    </Card>
  </Space>
}
