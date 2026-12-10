import { usePageCacheState } from '../hooks/usePageCacheState'
import InstanceIp from '../components/InstanceIp'
import {
  Alert,
  Button,
  Card,
  List,
  Modal,
  Table,
  Space,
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
import { deviceIssues } from '../utils/deviceIssues'
import { instanceHref } from '../utils/attention'
import './Dashboard.css'

export default function DashboardPage() {
  const { user } = useAuth()
  const [instances, setInstances, hasInstances] = usePageCacheState<Instance[]>(user?.id, 'instances', [])
  const [traffic, setTraffic, hasTraffic] = usePageCacheState<TrafficSummary | null>(user?.id, 'traffic-summary', null)
  const [consistency, setConsistency, hasConsistency] = usePageCacheState<ConsistencyIssueList | null>(user?.id, 'consistency', null)
  const [issueView, setIssueView] = useState<'all' | 'login' | 'stopped' | null>(null)
  const [attentionOpen, setAttentionOpen] = useState(false)
  const [pendingInstances, setLoadingInstances] = useState(true)
  const [pendingTraffic, setLoadingTraffic] = useState(true)
  const [pendingConsistency, setLoadingConsistency] = useState(true)
  const loadingInstances = pendingInstances && !hasInstances
  const loadingTraffic = pendingTraffic && !hasTraffic
  const loadingConsistency = pendingConsistency && !hasConsistency
  const [manualRefresh, setManualRefresh] = useState(false)
  const [refreshToken, setRefreshToken] = useState(0)
  const busy = useRef(false)
  const [error, setError] = useState<string | null>(null)

  const load = async (refresh = false) => {
    if (busy.current) return
    busy.current = true
    setManualRefresh(refresh)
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
      setManualRefresh(false)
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
    setManualRefresh(false)
  }

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { if (!document.hidden) void load() }, 300000)
    return () => window.clearInterval(timer)
  }, [user?.id, user?.has_credentials])

  const abnormalDevices = instances.filter((instance) => deviceIssues(instance).length > 0)
  const stoppedDevices = instances.filter((instance) => instance.state === 'stopped')
  const issueTitle = issueView === 'stopped' ? '已停机设备' : issueView === 'login' ? '登录异常设备' : '全部异常设备'
  const issueDevices = issueView === 'stopped' ? stoppedDevices : issueView === 'login' ? instances.filter((instance) => instance.login_status === 'abnormal') : abnormalDevices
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
    <div className="dashboard-dense"><PageContainer>
      <PageHeader
        title="总览"
        subtitle="实例、节点自愈、配置一致性与流量的整体状态。"
        extra={<Button
          onClick={() => void load(true)}
          loading={manualRefresh}
        >
          刷新
        </Button>}
      />

      {error && <Alert type="error" showIcon message={error} />}

      <Card size="small">
        <Space wrap size={[24, 8]}>
          <Link to="/instances">总设备 <Typography.Text strong>{loadingInstances ? '—' : instances.length}</Typography.Text></Link>
          <span>在用 <Typography.Text strong style={{ color: '#3f8600' }}>{loadingInstances ? '—' : running}</Typography.Text></span>
          <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={() => setIssueView('stopped')} disabled={loadingInstances}>停机 <Typography.Text strong>{loadingInstances ? '—' : stoppedDevices.length}</Typography.Text></Button>
          <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={() => setIssueView('all')} disabled={loadingInstances}>异常设备 <Typography.Text strong type={abnormalDevices.length ? 'danger' : 'secondary'}>{loadingInstances ? '—' : abnormalDevices.length}</Typography.Text></Button>
          <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={() => setIssueView('login')} disabled={loadingInstances}>登录异常 <Typography.Text strong type={instances.some((i) => i.login_status === 'abnormal') ? 'danger' : 'secondary'}>
            {loadingInstances ? '—' : instances.filter((i) => i.login_status === 'abnormal').length}</Typography.Text></Button>
          <span>凭证 <Typography.Text strong>{user.credential_count || 0}</Typography.Text></span>
          <Link to="/consistency">配置待处理 <b>{loadingConsistency ? '—' : consistency?.unresolved_count || 0}</b></Link>
        </Space>
      </Card>
      <Card size="small" loading={loadingInstances || loadingTraffic || loadingConsistency}>
        <Space wrap size={[12, 4]}>
          <Typography.Text strong>需要关注</Typography.Text>
          <Typography.Text strong style={{ color: attentionColor }}>{attentionItems.length} 项</Typography.Text>
          <Typography.Text type="secondary">{attentionItems.length
            ? `${criticalCount} 项需立即处理 · ${attentionItems.length - criticalCount} 项提醒`
            : '一切正常'}</Typography.Text>
          {attentionItems.length > 0 && <Button size="small" type="link" onClick={() => setAttentionOpen((open) => !open)}>
            {attentionOpen ? '收起' : '查看详情'}
          </Button>}
        </Space>
        {attentionOpen && attentionItems.length > 0 && <List<AttentionItem>
          size="small" dataSource={attentionItems} renderItem={(item) => <List.Item>
            <Space wrap size={[8, 0]}>
              <StatusDot color={item.severity === 'error' ? 'red' : 'orange'} label={item.severity === 'error' ? '需处理' : '提醒'} />
              <Link to={item.to}>{item.title}</Link>
              <Typography.Text type="secondary">{item.detail}</Typography.Text>
            </Space>
          </List.Item>} />}
      </Card>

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
      <Modal title={`${issueTitle}（${issueDevices.length} 台）`}
        open={issueView !== null} onCancel={() => setIssueView(null)} width={1100}
        footer={<Button onClick={() => setIssueView(null)}>关闭</Button>}>
        <Typography.Paragraph type="secondary">{issueView === 'stopped' ? '跨全部凭证展示当前列表中状态为已停机的设备，点击设备名称或详情可查看设备信息。' : '跨全部凭证，按最近保存的登录和监控结果展示；疑似异常也包含在内。正常停机、未测试、未启用监控不计入异常。'}</Typography.Paragraph>
        <Table<Instance> size="small" dataSource={issueDevices}
          rowKey={(row) => `${row.credential_id}/${row.region}/${row.name}`}
          scroll={{ x: 750 }} pagination={{ defaultPageSize: 50, pageSizeOptions: [50, 100, 200], showSizeChanger: true, showTotal: (total) => `共 ${total} 台` }}
          locale={{ emptyText: issueView === 'stopped' ? '暂无已停机设备' : '暂无异常设备' }} columns={[
            { title: '设备名称', width: 150, render: (_, row) => <Link to={instanceHref(row)} onClick={() => setIssueView(null)}>{row.name}</Link> },
            { title: 'AWS 凭证', width: 120, render: (_, row) => `${row.account_label || '凭证'} #${row.credential_id ?? '—'}` },
            { title: '地区 / 公网 IP', width: 210, render: (_, row) => <>{formatRegion(row.region)}<br /><InstanceIp instance={row} /></> },
            { title: issueView === 'stopped' ? '状态' : '异常原因', render: (_, row) => issueView === 'stopped' ? <Tag>已停机</Tag> : <Space direction="vertical" size={2}>{deviceIssues(row).map((reason) => <Typography.Text key={reason} type="danger" style={{ overflowWrap: 'anywhere' }}>{reason}</Typography.Text>)}</Space> },
            { title: '操作', width: 80, render: (_, row) => <Link to={instanceHref(row)} onClick={() => setIssueView(null)}>详情</Link> },
          ]} />
      </Modal>
    </PageContainer></div>
  )
}
