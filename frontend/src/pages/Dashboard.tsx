import {
  Alert,
  Button,
  Card,
  Col,
  List,
  Row,
  Space,
  Statistic,
  Tag,
  Typography,
} from 'antd'
import PageHeader, { PageContainer } from '../components/PageHeader'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import api, {
  Instance,
  ConsistencyIssueList,
  TrafficSummary,
  getErrorMessage,
} from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegion } from '../utils/regions'
import { buildAttentionItems, type AttentionItem } from '../utils/attention'
import DashboardUsage from '../components/DashboardUsage'
import StatusDot from '../components/StatusDot'

export default function DashboardPage() {
  const { user } = useAuth()
  const [instances, setInstances] = useState<Instance[]>([])
  const [traffic, setTraffic] = useState<TrafficSummary | null>(null)
  const [consistency, setConsistency] = useState<ConsistencyIssueList | null>(null)
  const [attentionOpen, setAttentionOpen] = useState(false)
  const [loadingInstances, setLoadingInstances] = useState(true)
  const [loadingTraffic, setLoadingTraffic] = useState(true)
  const [loadingConsistency, setLoadingConsistency] = useState(true)
  const [refreshToken, setRefreshToken] = useState(0)
  const busy = useRef(false)
  const [error, setError] = useState<string | null>(null)

  const load = async (refresh = false) => {
    if (busy.current) return
    busy.current = true
    if (refresh) setRefreshToken((value) => value + 1)
    setLoadingInstances(true)
    setLoadingTraffic(true)
    setLoadingConsistency(true)
    setError(null)
    if (!user?.has_credentials) {
      setInstances([])
      setTraffic(null)
      setLoadingInstances(false)
      setLoadingTraffic(false)
      setLoadingConsistency(false)
      busy.current = false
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
        .get<ConsistencyIssueList>('/consistency')
        .then((res) => setConsistency(res.data))
        .catch(reportError)
        .finally(() => setLoadingConsistency(false)),
    ]
    await Promise.allSettled(requests)
    busy.current = false
  }

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), 300000)
    return () => window.clearInterval(timer)
  }, [user?.has_credentials])

  const running = instances.filter((item) => item.state === 'running').length
  const attentionItems = useMemo(
    () => buildAttentionItems({
      instances,
      trafficRows: traffic?.instances.filter((row) => instances.some((instance) =>
        instance.credential_id === row.credential_id && instance.region === row.region && instance.name === row.name,
      )),
      unresolvedConsistency: consistency?.unresolved_count,
    }),
    [instances, traffic, consistency],
  )
  const criticalCount = attentionItems.filter((item) => item.severity === 'error').length
  const attentionColor = criticalCount
    ? '#cf1322'
    : attentionItems.length
      ? '#d46b08'
      : '#3f8600'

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
        subtitle="实例、节点自愈、配置一致性与流量的整体状态。"
        extra={<Button
          onClick={() => void load(true)}
          loading={loadingInstances || loadingTraffic || loadingConsistency}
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
        <Col xs={24} lg={24}>
          <Card
            title="需要关注"
            loading={loadingInstances || loadingTraffic || loadingConsistency}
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
      </Row>

      <DashboardUsage instances={instances} traffic={traffic} refreshToken={refreshToken} />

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
