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
import PageHeader, { PageContainer } from '../components/PageHeader'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import api, {
  EntryPoint,
  EntryProbeLog,
  Instance,
  ConsistencyIssueList,
  SniEntry,
  TrafficSummary,
  V2Node,
  getErrorMessage,
} from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegion } from '../utils/regions'
import { buildAttentionItems, type AttentionItem } from '../utils/attention'
import { entryStatusMeta } from '../utils/status'
import StatusDot from '../components/StatusDot'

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

export default function DashboardPage() {
  const { user } = useAuth()
  const [instances, setInstances] = useState<Instance[]>([])
  const [traffic, setTraffic] = useState<TrafficSummary | null>(null)
  const [entries, setEntries] = useState<EntryPoint[]>([])
  const [events, setEvents] = useState<EntryProbeLog[]>([])
  const [consistency, setConsistency] = useState<ConsistencyIssueList | null>(null)
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [sniEntries, setSniEntries] = useState<SniEntry[]>([])
  const [attentionOpen, setAttentionOpen] = useState(false)
  const [loadingInstances, setLoadingInstances] = useState(true)
  const [loadingTraffic, setLoadingTraffic] = useState(true)
  const [loadingEntries, setLoadingEntries] = useState(true)
  const [loadingEvents, setLoadingEvents] = useState(true)
  const [loadingConsistency, setLoadingConsistency] = useState(true)
  const [loadingAttentionExtras, setLoadingAttentionExtras] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = async (refresh = false) => {
    setLoadingInstances(true)
    setLoadingTraffic(true)
    setLoadingEntries(true)
    setLoadingEvents(true)
    setLoadingConsistency(true)
    setLoadingAttentionExtras(true)
    setError(null)
    if (!user?.has_credentials) {
      setInstances([])
      setTraffic(null)
      setEntries([])
      setEvents([])
      setNodes([])
      setSniEntries([])
      setLoadingInstances(false)
      setLoadingTraffic(false)
      setLoadingEntries(false)
      setLoadingEvents(false)
      setLoadingConsistency(false)
      setLoadingAttentionExtras(false)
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
      Promise.all([
        api.get<{ nodes: V2Node[] }>('/integrations/xiaov2board/nodes'),
        api.get<SniEntry[]>('/sni'),
      ])
        .then(([nodeRes, sniRes]) => {
          setNodes((nodeRes.data.nodes || []).filter((node) => node.type === 'v2node'))
          setSniEntries(sniRes.data)
        })
        .catch(reportError)
        .finally(() => setLoadingAttentionExtras(false)),
    ]
    await Promise.allSettled(requests)
  }

  useEffect(() => {
    void load()
  }, [user?.has_credentials])

  const running = instances.filter((item) => item.state === 'running').length
  const attentionItems = useMemo(
    () => buildAttentionItems({
      instances,
      trafficRows: traffic?.instances,
      nodes,
      sniEntries,
      unresolvedConsistency: consistency?.unresolved_count,
    }),
    [instances, traffic, nodes, sniEntries, consistency],
  )
  const criticalCount = attentionItems.filter((item) => item.severity === 'error').length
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
    <PageContainer>
      <PageHeader
        title="总览"
        subtitle="实例、节点自愈、入口池、配置一致性与流量的整体状态。"
        extra={<Button
          onClick={() => void load(true)}
          loading={loadingInstances || loadingTraffic || loadingEntries || loadingEvents || loadingConsistency || loadingAttentionExtras}
        >
          刷新
        </Button>}
      />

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
            loading={loadingInstances || loadingTraffic || loadingConsistency || loadingAttentionExtras}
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
                : `${criticalCount} 项需要立即处理，${attentionItems.length - criticalCount} 项提醒`}
            </Typography.Text>
            {attentionOpen && attentionItems.length > 0 && (
              <List<AttentionItem>
                style={{ marginTop: 12 }}
                size="small"
                dataSource={attentionItems}
                renderItem={(item) => (
                  <List.Item>
                    <Space direction="vertical" size={2}>
                      <Space wrap>
                        <StatusDot
                          color={item.severity === 'error' ? 'red' : 'orange'}
                          label={item.severity === 'error' ? '需处理' : '提醒'}
                        />
                        <Link to={item.to}>{item.title}</Link>
                      </Space>
                      <Typography.Text type="secondary">{item.detail}</Typography.Text>
                    </Space>
                  </List.Item>
                )}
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
          locale={{ emptyText: '暂无流量数据，可到「流量监控」页手动同步' }}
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
    </PageContainer>
  )
}
