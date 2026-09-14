import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  List,
  Row,
  Space,
  Statistic,
  Tag,
  Timeline,
  Typography,
} from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import api, {
  EntryPoint,
  EntryProbeLog,
  Instance,
  ConsistencyIssueList,
  TrafficSummary,
  getErrorMessage,
} from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegion } from '../utils/regions'
import { entryStatusMeta, monitorStatusMeta } from '../utils/status'
import StatusDot from '../components/StatusDot'

const attentionStatuses = new Set([
  'suspect',
  'signal_mismatch',
  'blocked',
  'service_down',
  'panel_down',
  'panel_unknown',
  'needs_confirmation',
  'error',
])

type AttentionItem =
  | { kind: 'monitor'; instance: Instance }
  | { kind: 'traffic'; traffic: TrafficSummary['instances'][number] }

function relativeTime(value: string): string {
  const timestamp = new Date(value).getTime()
  if (!Number.isFinite(timestamp)) return value
  const seconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000))
  if (seconds < 60) return '刚刚'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  return days < 30 ? `${days} 天前` : new Date(timestamp).toLocaleString()
}

function instancePath(instance: Pick<Instance, 'region' | 'name' | 'credential_id'>): string {
  const credential = instance.credential_id ?? ''
  return `/instances/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}?credential_id=${credential}`
}

export default function DashboardPage() {
  const { user } = useAuth()
  const [instances, setInstances] = useState<Instance[]>([])
  const [traffic, setTraffic] = useState<TrafficSummary | null>(null)
  const [entries, setEntries] = useState<EntryPoint[]>([])
  const [events, setEvents] = useState<EntryProbeLog[]>([])
  const [consistency, setConsistency] = useState<ConsistencyIssueList | null>(null)
  const [attentionOpen, setAttentionOpen] = useState(false)
  const [loadingInstances, setLoadingInstances] = useState(true)
  const [loadingTraffic, setLoadingTraffic] = useState(true)
  const [loadingEntries, setLoadingEntries] = useState(true)
  const [loadingEvents, setLoadingEvents] = useState(true)
  const [loadingConsistency, setLoadingConsistency] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = async (refresh = false) => {
    setLoadingInstances(true)
    setLoadingTraffic(true)
    setLoadingEntries(true)
    setLoadingEvents(true)
    setLoadingConsistency(true)
    setError(null)
    if (!user?.has_credentials) {
      setInstances([])
      setTraffic(null)
      setEntries([])
      setEvents([])
      setLoadingInstances(false)
      setLoadingTraffic(false)
      setLoadingEntries(false)
      setLoadingEvents(false)
      setLoadingConsistency(false)
      return
    }

    const reportError = (err: unknown) =>
      setError((current) => current || getErrorMessage(err))
    const requests = [
      api
        .get<Instance[]>('/instances', { params: refresh ? { refresh: true } : {} })
        .then((res) => setInstances(res.data))
        .catch(reportError)
        .finally(() => setLoadingInstances(false)),
      api
        .get<TrafficSummary>('/traffic/summary')
        .then((res) => setTraffic(res.data))
        .catch(reportError)
        .finally(() => setLoadingTraffic(false)),
      api
        .get<EntryPoint[]>('/entries')
        .then((res) => setEntries(res.data))
        .catch(reportError)
        .finally(() => setLoadingEntries(false)),
      api
        .get<EntryProbeLog[]>('/entries/logs', { params: { limit: 10 } })
        .then((res) => setEvents(res.data))
        .catch(reportError)
        .finally(() => setLoadingEvents(false)),
      api
        .get<ConsistencyIssueList>('/consistency')
        .then((res) => setConsistency(res.data))
        .catch(reportError)
        .finally(() => setLoadingConsistency(false)),
    ]
    await Promise.allSettled(requests)
  }

  useEffect(() => {
    void load()
  }, [user?.has_credentials])

  const running = instances.filter((item) => item.state === 'running').length
  const overLimit = traffic?.instances.filter((item) => item.over_limit) || []
  const monitorAlerts = instances.filter((item) =>
    attentionStatuses.has(item.monitor_status || ''),
  )
  const attentionItems = useMemo<AttentionItem[]>(
    () => [
      ...monitorAlerts.map((instance) => ({ kind: 'monitor' as const, instance })),
      ...overLimit.map((item) => ({ kind: 'traffic' as const, traffic: item })),
    ],
    [instances, traffic],
  )
  const criticalCount = monitorAlerts.filter((item) =>
    ['blocked', 'service_down', 'panel_down', 'error'].includes(item.monitor_status || ''),
  ).length
  const attentionColor = criticalCount
    ? '#cf1322'
    : attentionItems.length
      ? '#d46b08'
      : '#3f8600'
  const healthyEntries = entries.filter((item) => item.status === 'healthy').length
  const unhealthyEntries = entries.filter((item) => item.status === 'unhealthy').length
  const unknownEntries = entries.length - healthyEntries - unhealthyEntries

  if (!user?.has_credentials) {
    return (
      <Alert
        type="info"
        showIcon
        message="尚未绑定 AWS 凭证"
        description={
          <span>
            请先到 <Link to="/credentials">AWS 凭证</Link> 页面绑定 Access Key（可绑定多组），再管理
            Lightsail 实例。
          </span>
        }
      />
    )
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Typography.Title level={3} style={{ margin: 0 }}>
          总览
        </Typography.Title>
        <Button
          onClick={() => void load(true)}
          loading={loadingInstances || loadingTraffic || loadingEntries || loadingEvents || loadingConsistency}
        >
          刷新
        </Button>
      </div>

      {error && <Alert type="error" showIcon message={error} />}

      <Row gutter={[16, 16]} align="stretch">
        <Col xs={24} sm={12} lg={6}>
          <Card loading={loadingInstances} style={{ height: '100%' }}>
            <Statistic title="实例总数" value={instances.length} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card loading={loadingInstances} style={{ height: '100%' }}>
            <Statistic title="运行中" value={running} valueStyle={{ color: '#3f8600' }} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card style={{ height: '100%' }}>
            <Statistic title="绑定凭证数" value={user.credential_count || 0} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Link to="/consistency" style={{ color: 'inherit' }}>
            <Card hoverable loading={loadingConsistency} style={{ height: '100%' }}>
              <Statistic
                title="配置一致性"
                value={consistency?.unresolved_count || 0}
                suffix="项待处理"
                valueStyle={{ color: consistency?.unresolved_count ? '#cf1322' : '#3f8600' }}
              />
            </Card>
          </Link>
        </Col>
        <Col xs={24} lg={16}>
          <Card
            title="需要关注"
            loading={loadingInstances || loadingTraffic}
            style={{ height: '100%' }}
            extra={
              attentionItems.length > 0 ? (
                <Button type="link" onClick={() => setAttentionOpen((open) => !open)}>
                  {attentionOpen ? '收起' : '查看详情'}
                </Button>
              ) : null
            }
          >
            <Statistic
              value={attentionItems.length}
              suffix="项"
              valueStyle={{ color: attentionColor }}
            />
            <Typography.Text type="secondary">
              {attentionItems.length === 0
                ? '一切正常'
                : `${monitorAlerts.length} 台监控异常，${overLimit.length} 台流量超限`}
            </Typography.Text>
            {attentionOpen && attentionItems.length > 0 && (
              <List<AttentionItem>
                style={{ marginTop: 12 }}
                size="small"
                dataSource={attentionItems}
                renderItem={(item) => {
                  if (item.kind === 'monitor') {
                    const status = item.instance.monitor_status || 'error'
                    const meta = monitorStatusMeta[status] || { label: status, color: 'red' }
                    return (
                      <List.Item>
                        <Space direction="vertical" size={2}>
                          <Space wrap>
                            <StatusDot color={meta.color} label={meta.label} />
                            <Link to={instancePath(item.instance)}>
                              {formatRegion(item.instance.region)} / {item.instance.name}
                            </Link>
                          </Space>
                          <Typography.Text type="secondary">
                            {item.instance.monitor_message || '监控状态异常，请进入实例详情检查'}
                          </Typography.Text>
                        </Space>
                      </List.Item>
                    )
                  }
                  return (
                    <List.Item>
                      <Space direction="vertical" size={2}>
                        <Space wrap>
                          <Tag color={item.traffic.auto_stop_on_limit ? 'red' : 'orange'}>
                            流量超限
                          </Tag>
                          <Link
                            to={instancePath({
                              region: item.traffic.region,
                              name: item.traffic.name,
                              credential_id: item.traffic.credential_id,
                            })}
                          >
                            {formatRegion(item.traffic.region)} / {item.traffic.name}
                          </Link>
                        </Space>
                        <Typography.Text type="secondary">
                          已用 {item.traffic.total_gb} GB
                          {item.traffic.limit_gb != null
                            ? `，限额 ${item.traffic.limit_gb} GB`
                            : ''}
                          {item.traffic.auto_stop_on_limit ? '；已开启自动关机' : '；仅告警'}
                        </Typography.Text>
                      </Space>
                    </List.Item>
                  )
                }}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Link to="/entries" style={{ color: 'inherit' }}>
            <Card hoverable loading={loadingEntries} style={{ height: '100%' }} title="入口池">
              <Statistic
                title="入口总数"
                value={entries.length}
                valueStyle={{ color: unhealthyEntries ? '#cf1322' : '#3f8600' }}
              />
              <Space wrap style={{ marginTop: 12 }}>
                <StatusDot
                  color={entryStatusMeta.healthy.color}
                  label={`${entryStatusMeta.healthy.label} ${healthyEntries}`}
                />
                <StatusDot
                  color={entryStatusMeta.unhealthy.color}
                  label={`${entryStatusMeta.unhealthy.label} ${unhealthyEntries}`}
                />
                <StatusDot
                  color={entryStatusMeta.unknown.color}
                  label={`${entryStatusMeta.unknown.label} ${unknownEntries}`}
                />
              </Space>
            </Card>
          </Link>
        </Col>
      </Row>

      <Card
        title="最近事件"
        loading={loadingEvents}
        extra={<Link to="/entry-logs">查看全部</Link>}
      >
        {events.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无入口池事件" />
        ) : (
          <Timeline
            items={events.map((event) => ({
              color: event.level === 'error' ? 'red' : event.level === 'warn' ? 'orange' : 'gray',
              children: (
                <Space direction="vertical" size={2}>
                  <Space wrap>
                    <Tag>{event.entry_name || '已删除入口'}</Tag>
                    <Typography.Text>{event.summary}</Typography.Text>
                  </Space>
                  <Typography.Text
                    type="secondary"
                    title={new Date(event.created_at).toLocaleString()}
                  >
                    {relativeTime(event.created_at)}
                  </Typography.Text>
                </Space>
              ),
            }))}
          />
        )}
      </Card>

      <Card title={`地区总流量（${traffic?.year_month || '-'}）`} loading={loadingTraffic}>
        <Typography.Paragraph type="secondary" style={{ marginTop: 0 }}>
          同地区多台实例流量会相加。例如 2 台各 1024 GB → 该地区显示 2048 GB。
        </Typography.Paragraph>
        <List
          dataSource={traffic?.by_region || []}
          locale={{ emptyText: '暂无流量数据，可到「流量」页手动同步' }}
          renderItem={(item) => (
            <List.Item>
              <Space>
                <Tag color="blue">{formatRegion(item.region)}</Tag>
                <span>
                  总流量 <b>{item.total_gb}</b> GB
                </span>
                <Typography.Text type="secondary">（{item.instance_count} 台）</Typography.Text>
              </Space>
            </List.Item>
          )}
        />
      </Card>
    </Space>
  )
}
