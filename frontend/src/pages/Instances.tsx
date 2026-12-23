import ResizableTable from '../components/ResizableTable'
import { usePageCacheState } from '../hooks/usePageCacheState'
import InstanceIp from '../components/InstanceIp'
import {
  Alert,
  Button,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  Tooltip,
  message,
  Modal,
  Card,
  Select,
  Segmented,
  Row,
  Col,
  Switch,
  Radio,
  Dropdown,
  Grid,
  List,
} from 'antd'
import type { MenuProps } from 'antd'
import { DownOutlined, FolderOutlined, ArrowLeftOutlined } from '@ant-design/icons'
import TrafficCycle from '../components/TrafficCycle'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import api, { CredentialItem, CredentialOut, Instance, getErrorMessage } from '../api/client'
import UnifiedAssets from './Assets'
import { useAuth } from '../auth/AuthContext'
import { formatRegion } from '../utils/regions'
import { monitorStatusMeta, loginStatusMeta } from '../utils/status'
import { sortTraffic, trafficMetrics, trafficSortOptions, type TrafficSort } from '../utils/trafficSort'
import StatusDot from '../components/StatusDot'
import BatchInstanceActions from '../components/BatchInstanceActions'
import SshTerminal from '../components/SshTerminal'
import ColumnFilter, { type FilterGroup } from '../components/ColumnFilter'
import { allocationUsage, facetCounts, filterDevices, filterValue, hardwareLabel, type DeviceFilters, type FilterKey } from '../utils/instanceFilters'
import './Instances.css'
import SystemReset from '../components/SystemReset'

const canChangePasswordForTerminal = (row: Instance) => row.state === 'running' && !!row.public_ip && !!row.blueprint_id && !/windows|^win_|freebsd/i.test(row.blueprint_id)

const stateColor: Record<string, string> = {
  running: 'green',
  stopped: 'default',
  pending: 'processing',
  stopping: 'orange',
  starting: 'processing',
}

interface PanelNode {
  id: number
  type: string
  name?: string | null
  host?: string | null
  available_status?: number | null
  traffic_bytes?: number
  enabled?: boolean
}

export default function InstancesPage() {
  const {user}=useAuth()
  const [all,setAll]=useState(false)
  if (!user?.is_admin || import.meta.env.VITE_CTYUN_ORIGIN !== '/wing') return <AwsInstances/>
  return <>
    <div style={{display:'flex',gap:6,marginBottom:8}}>
      <Button size="small" type={!all?'primary':'default'} onClick={()=>setAll(false)}>AWS 操作</Button>
      <Button size="small" type={all?'primary':'default'} onClick={()=>setAll(true)}>统一实例列表</Button>
      <Link to="/ctyun">天翼云开机</Link>
    </div>
    {all ? <UnifiedAssets unified/> : <AwsInstances/>}
  </>
}
function AwsInstances() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [data, setData, hasData] = usePageCacheState<Instance[]>(user?.id, 'instances', [])
  const [creds, setCreds] = usePageCacheState<CredentialItem[]>(user?.id, 'credentials', [])
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [folderView, setFolderView] = useState(false)
  const [filterRegion, setFilterRegion] = useState('all')
  const [terminal, setTerminal] = useState<Instance | null>(null)
  const [filterState, setFilterState] = useState('all')
  const [filterFirewall, setFilterFirewall] = useState('all')
  const [filterMonitor, setFilterMonitor] = useState('all')
  const [filterIp, setFilterIp] = useState('all')
  const [filterHardware, setFilterHardware] = useState('all')
  const [filterSystem, setFilterSystem] = useState('all')
  const [filterName, setFilterName] = useState('')
  const [filterUsed, setFilterUsed] = useState('all')
  const [filterMonthly, setFilterMonthly] = useState('all')
  const [filterPolicy, setFilterPolicy] = useState('all')
  const [filterLogin, setFilterLogin] = useState('all')
  const [trafficSort, setTrafficSort] = useState<TrafficSort>('default')
  const [filterCred, setFilterCred] = useState<number | 'all'>('all')
  const [loading, setLoading] = useState(false)
  const [manualRefresh, setManualRefresh] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const initialLoading = loading && !hasData
  const [acting, setActing] = useState<string | null>(null)
  const [limitModal, setLimitModal] = useState<Instance | null>(null)
  const [deleteModal, setDeleteModal] = useState<Instance | null>(null)
  const [resetModal, setResetModal] = useState<Instance | null>(null)
  const [replaceModal, setReplaceModal] = useState<Instance | null>(null)
  const [deletePanelAction, setDeletePanelAction] = useState<'keep' | 'disable' | 'delete'>('keep')
  const [panelNodes, setPanelNodes] = usePageCacheState<PanelNode[]>(user?.id, 'panel-nodes', [])
  const [limitForm] = Form.useForm()
  const [replaceForm] = Form.useForm()
  const loadSequence = useRef(0)
  const requestInFlight = useRef(false)
  const screens = Grid.useBreakpoint()
  const isMobile = !screens.md

  const loadCreds = async () => {
    try {
      const res = await api.get<CredentialOut>('/credentials')
      setCreds(res.data.items || [])
    } catch {
      /* ignore */
    }
  }

  const load = async (refresh = false) => {
    const sequence = ++loadSequence.current
    requestInFlight.current = true
    setLoading(true)
    setManualRefresh(refresh)
    try {
      const params = {
        ...(refresh ? { refresh: true } : {}),
      }
      const res = await api.get<Instance[]>('/instances', { params })
      if (sequence === loadSequence.current) {
        setData(res.data)
        setRefreshError('')
      }
      if (user?.is_admin) {
        void api
          .get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes')
          .then((panelRes) => {
            if (sequence === loadSequence.current) setPanelNodes(panelRes.data.nodes || [])
          })
          .catch(() => {
            /* Keep the last node snapshot on transient network failure. */
          })
      }
    } catch (err) {
      if (sequence === loadSequence.current) setRefreshError(getErrorMessage(err))
    } finally {
      if (sequence === loadSequence.current) { requestInFlight.current = false; setLoading(false); setManualRefresh(false) }
    }
  }

  useEffect(() => {
    if (user?.has_credentials) {
      void loadCreds()
      void load()
      const timer = window.setInterval(() => { if (!document.hidden && !requestInFlight.current) void load() }, 300000)
      return () => { window.clearInterval(timer); loadSequence.current++ }
    }
  }, [user?.id, user?.has_credentials])

  const runAction = async (
    inst: Instance,
    action: string,
    panelAction: 'keep' | 'disable' | 'delete' = 'keep',
  ) => {
    const key = `${inst.credential_id}/${inst.region}/${inst.name}:${action}`
    setActing(key)
    try {
      const q = { credential_id: inst.credential_id || undefined }
      if (action === 'delete') {
        const res = await api.delete(`/instances/${inst.region}/${inst.name}`, {
          params: { ...q, panel_action: panelAction },
        })
        message.success(res.data.message || '已删除')
        setData((prev) => prev.filter((row) => row !== inst))
      } else if (action === 'change-ip') {
        const res = await api.post(`/instances/${inst.region}/${inst.name}/change-ip`, null, {
          params: q,
        })
        message.success(
          `换 IP 成功：${res.data.old_ip || '-'} → ${res.data.new_ip || res.data.static_ip_name}`,
        )
        setData((prev) =>
          prev.map((row) =>
            row === inst
              ? {
                  ...row,
                  public_ip: res.data.new_ip || row.public_ip,
                  static_ip_name: res.data.static_ip_name,
                  is_static_ip: true,
                }
              : row,
          ),
        )
      } else {
        const res = await api.post(`/instances/${inst.region}/${inst.name}/${action}`, null, {
          params: q,
        })
        message.success(res.data.message || '操作已提交')
        const nextState = action === 'stop' ? 'stopping' : action === 'start' ? 'starting' : 'pending'
        setData((prev) =>
          prev.map((row) => (row === inst ? { ...row, state: nextState } : row)),
        )
      }
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setActing(null)
    }
  }

  const confirmReplace = async () => {
    if (!replaceModal) return
    const values = await replaceForm.validateFields()
    const oldInstance = replaceModal
    Modal.confirm({
      title: '再次确认换机',
      content: `确认创建 ${values.new_instance_name}、迁移节点并停止老实例 ${oldInstance.name}？创建后会等新机端口可连（最长 ${values.ready_timeout_minutes || 10} 分钟），期间请勿关闭或重复提交；连不上会自动回滚，老机不会被停。`,
      okText: '确认创建并迁移',
      cancelText: '返回检查',
      okButtonProps: { danger: true },
      onOk: async () => {
        const key = `${oldInstance.credential_id}/${oldInstance.region}/${oldInstance.name}:replace`
        setActing(key)
        try {
          const payload = {
            new_instance_name: values.new_instance_name,
            bundle_id: values.bundle_id || null,
            target_region: values.target_region || null,
            ready_timeout_minutes: values.ready_timeout_minutes || 10,
            allow_empty_startup_script: Boolean(values.allow_empty_startup_script),
          }
          const res = await api.post(
            `/instances/${oldInstance.region}/${oldInstance.name}/replace`,
            payload,
            {
              params: { credential_id: oldInstance.credential_id || undefined },
              timeout: 1200000,
            },
          )
          message.success(res.data.message || '换机完成')
          setReplaceModal(null)
          replaceForm.resetFields()
          await load(true)
        } catch (err) {
          message.error(getErrorMessage(err))
          throw err
        } finally {
          setActing(null)
        }
      },
    })
  }

  const rowKey = (row: Instance) => `${row.credential_id}/${row.region}/${row.name}`
  const detailPath = (row: Instance) =>
    `/instances/${row.region}/${row.name}?credential_id=${row.credential_id || ''}`
  const accountLabel = (row: Instance) =>
    row.account_label || (row.credential_id ? `#${row.credential_id}` : '-')

  const renderHardware = (row: Instance) => {
    const cpu = row.cpu_count, ram = row.ram_size_gb
    const config = hardwareLabel(row)
    const known = config !== 'unknown'
    return <Tooltip title={known ? `${cpu} vCPU · ${ram} GB 内存（AWS 实际配置）` : 'AWS 暂未返回配置，请刷新列表'}>
      <span>{known ? config : '未知'}</span>
    </Tooltip>
  }

  const renderIp = (row: Instance) => (
    <span>
      <InstanceIp instance={row} />
      {row.is_static_ip ? <Tag style={{ marginLeft: 6 }}>静态</Tag> : null}
    </span>
  )

  const renderLogin = (row: Instance) => {
    const meta = loginStatusMeta[row.login_status || 'unchecked'] || loginStatusMeta.unchecked
    return <Tooltip title={`${row.login_message || '尚未执行 SSH root 密码登录测试'}${row.login_checked_at ? ` · 检查时间：${new Date(row.login_checked_at).toLocaleString()}` : ''}`}>
      <span className="instance-inline">
        <Tag color={meta.color}>{meta.label}</Tag>
        {row.login_checked_at && <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {new Date(row.login_checked_at).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })}
        </Typography.Text>}
      </span>
    </Tooltip>
  }

  const renderFirewall = (row: Instance) => (
    <Tooltip title={row.firewall_error || (row.firewall_checked_at ? `检查于 ${new Date(row.firewall_checked_at).toLocaleString()}` : '勾选实例后批量检查 AWS 防火墙规则')}>
      <Tag color={row.firewall_error ? 'error' : row.firewall_all_open === true ? 'success' : row.firewall_all_open === false ? 'warning' : undefined}>
        {row.firewall_error ? '检查失败' : row.firewall_all_open === true ? '全部开放' : row.firewall_all_open === false ? '未全部开放' : '未检查'}
      </Tag>
    </Tooltip>
  )

  const renderUsedTraffic = (row: Instance) => {
    const { ratio, status } = allocationUsage(row)
    const color = status === 'normal' ? 'green' : status === 'warning' ? 'orange' : 'red'
    return <span className="instance-inline">
      <span>{row.traffic?.total_gb == null ? '未采集' : `${row.traffic.total_gb} GB`}</span>
      <Tooltip title="套餐占比 = 本月已用 ÷ AWS 月总流量。80% 预警、95% 高风险、100% 已达总量；仅作提示，停机按你设置的门限和策略执行。AWS 实际计费以账单为准。">
        {ratio === null ? <Typography.Text type="secondary">占比未知</Typography.Text> : <Tag color={color}>{Number((ratio * 100).toFixed(1))}%</Tag>}
      </Tooltip>
    </span>
  }
  const renderMonthlyTotal = (row: Instance) => <Tooltip title="AWS 分配的月总流量，与平台门限独立；不是实时计费余量。">{row.monthly_transfer_gb == null ? '未提供' : `${row.monthly_transfer_gb} GB`}</Tooltip>
  const renderTrafficPolicy = (row: Instance) => {
    const metrics = trafficMetrics(row)
    return <span className="instance-inline">
      <span>{metrics.limit == null ? '未设门限' : `${metrics.limit} GB`}</span>
      {metrics.remaining !== null && metrics.ratio !== null && <Tooltip title={`距平台门限 ${Number(metrics.remaining.toFixed(2))} GB；使用比例 ${Number((metrics.ratio * 100).toFixed(1))}%`}>
        <Typography.Text type={metrics.remaining <= 0 ? 'danger' : metrics.ratio >= 0.9 ? 'warning' : 'secondary'} style={{ fontSize: 12 }}>
          {metrics.remaining < 0 ? `已超 ${Number((-metrics.remaining).toFixed(2))}` : `剩 ${Number(metrics.remaining.toFixed(2))}`} GB · {Number((metrics.ratio * 100).toFixed(1))}%
        </Typography.Text>
      </Tooltip>}
      <Tag color={row.auto_stop_on_limit ? 'orange' : undefined}>超限{row.auto_stop_on_limit ? '关机' : '仅告警'}</Tag>
    </span>
  }

  const renderLinkage = (row: Instance) => {
    const meta = monitorStatusMeta[row.monitor_status || 'disabled'] || {
      label: row.monitor_status || '未知',
      color: 'default',
    }
    const node = panelNodes.find(
      (item) => item.id === row.xiaov2board_node_id && item.type === row.xiaov2board_node_type,
    )
    const panelGb = Number(((node?.traffic_bytes || 0) / (1024 ** 3)).toFixed(2))
    return (
      <div className="instance-inline">
        <Space size={8} wrap={isMobile}>
          <StatusDot color={meta.color} label={meta.label} />
          {node ? (
            <StatusDot
              color={Number(node.available_status || 0) > 0 ? 'green' : 'red'}
              label={`面板${Number(node.available_status || 0) > 0 ? '在线' : '离线'}`}
            />
          ) : row.xiaov2board_node_id ? (
            <StatusDot color="orange" label="节点读取失败" />
          ) : (
            <StatusDot color="default" label="未绑节点" />
          )}
        </Space>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {row.monitor_enabled
            ? `TCP ${row.monitor_port || 443}${row.auto_change_ip ? ' · 自动换 IP' : ''}`
            : '尚未配置'}
        </Typography.Text>
        {node ? (
          <Typography.Text
            type={node.host && row.public_ip && node.host !== row.public_ip ? 'danger' : 'secondary'}
            style={{ fontSize: 12 }}
          >
            {node.host === row.public_ip ? 'IP 一致' : `面板 ${node.host || '-'}`} · {panelGb} GB
          </Typography.Text>
        ) : null}
      </div>
    )
  }

  const renderActions = (row: Instance) => {
    const busy = (action: string) => acting === `${rowKey(row)}:${action}`
    const running = row.state === 'running'
    const stopped = row.state === 'stopped'
    const canReplace = row.xiaov2board_node_type === 'v2node' && Boolean(row.xiaov2board_node_id)
    const moreItems: MenuProps['items'] = [
      { key: 'reboot', label: '重启', disabled: !running },
      { key: 'change-ip', label: '换 IP' },
      { key: 'replace', label: canReplace ? '换机' : '换机（需绑定 v2node）', disabled: !canReplace },
      ...(user?.is_admin ? [{ key: 'reset-system', label: '重置系统' }] : []),
      { key: 'limit', label: '限额与超限策略' },
      { type: 'divider' },
      { key: 'delete', label: '删除实例', danger: true },
    ]
    const onMore: MenuProps['onClick'] = ({ key }) => {
      if (key === 'reboot') {
        Modal.confirm({ title: `确认重启 ${row.name}？`, content: '重启可能中断运行中的服务。', onOk: () => runAction(row, 'reboot') })
      } else if (key === 'change-ip') {
        Modal.confirm({
          title: `确认给 ${row.name} 更换静态 IP？`,
          content: '将分配新静态 IP，并释放旧静态 IP。',
          okText: '确认换 IP',
          cancelText: '取消',
          onOk: () => runAction(row, 'change-ip'),
        })
      } else if (key === 'replace') {
        setReplaceModal(row)
        replaceForm.setFieldsValue({
          new_instance_name: `${row.name.slice(0, 60)}-new`,
          bundle_id: undefined,
          target_region: undefined,
          ready_timeout_minutes: 10,
          allow_empty_startup_script: false,
        })
      } else if (key === 'reset-system') {
        setResetModal(row)
      } else if (key === 'limit') {
        setLimitModal(row)
        limitForm.setFieldsValue({
          monthly_limit_gb: row.monthly_limit_gb,
          auto_stop_on_limit: !!row.auto_stop_on_limit,
          note: row.note,
        })
      } else if (key === 'delete') {
        setDeleteModal(row)
        setDeletePanelAction(row.xiaov2board_node_id ? 'disable' : 'keep')
      }
    }
    return (
      <Space className="instance-actions" wrap={isMobile} size={4}>
        {stopped ? (
          <Button size="small" type="primary" loading={busy('start')} onClick={() => void runAction(row, 'start')}>
            开机
          </Button>
        ) : (
          <Button size="small" disabled={!running} loading={busy('stop')} onClick={() => void runAction(row, 'stop')}>
            关机
          </Button>
        )}
        <Button size="small" onClick={() => navigate(detailPath(row))}>详情</Button>
        {user?.is_admin && <Button size="small" disabled={!canChangePasswordForTerminal(row)} onClick={() => setTerminal(row)}>登录</Button>}
        <Dropdown menu={{ items: moreItems, onClick: onMore }} trigger={['click']}>
          <Button size="small" loading={busy('change-ip') || busy('replace') || busy('delete')}>
            更多 <DownOutlined />
          </Button>
        </Dropdown>
      </Space>
    )
  }

  if (!user?.has_credentials) {
    return (
      <Alert
        type="info"
        showIcon
        message="请先绑定 AWS 凭证"
        description={<Link to="/credentials">前往绑定</Link>}
      />
    )
  }

  const folderRoot = folderView && filterCred === 'all'
  const activeFolder = creds.find((credential) => credential.id === filterCred)
  const filters: DeviceFilters = { credential: String(filterCred), region: filterRegion, state: filterState, login: filterLogin, firewall: filterFirewall, monitor: filterMonitor, ip: filterIp, system: filterSystem, hardware: filterHardware, used: filterUsed, monthly: filterMonthly, policy: filterPolicy, search: filterName }
  const nameQuery = filterName.trim().toLowerCase()
  const visibleData = sortTraffic(filterDevices(data, filters), trafficSort)
  const hasFilters = !!nameQuery || Object.entries(filters).some(([key, value]) => key !== 'search' && value !== 'all')
  const setters = { credential: (value: string) => setFilterCred(value === 'all' ? 'all' : Number(value)), region: setFilterRegion, state: setFilterState, login: setFilterLogin, firewall: setFilterFirewall, monitor: setFilterMonitor, ip: setFilterIp, system: setFilterSystem, hardware: setFilterHardware, used: setFilterUsed, monthly: setFilterMonthly, policy: setFilterPolicy }
  const setFilter = (key: FilterKey, value: string) => { setters[key](value); setPage(1); setSelectedKeys([]) }
  const setSearch = (value: string) => { setFilterName(value); setPage(1); setSelectedKeys([]) }
  const labels: Record<FilterKey, Record<string, string>> = {
    used: { unknown: '占比未知 / 数据不足', normal: '套餐占比低于 80%', warning: '套餐占比 80%–95%', risk: '套餐占比 95%–100%', exceeded: '套餐占比达到或超过 100%' },
    monthly: { unknown: '月总流量未提供', ...Object.fromEntries(data.filter((row) => filterValue(row, 'monthly') !== 'unknown').map((row) => [filterValue(row, 'monthly'), `${row.monthly_transfer_gb} GB`])) },
    policy: { unset: '未设门限', alert: '已设门限 · 仅告警', stop: '已设门限 · 超限关机' },
    credential: Object.fromEntries(creds.map((c) => [String(c.id), `${c.account_label || '凭证'} #${c.id}`])),
    region: Object.fromEntries([...new Set(data.map((row) => row.region))].map((value) => [value, formatRegion(value)])),
    state: { running: '运行中', stopped: '已停机', pending: '处理中', starting: '开机中', stopping: '关机中' },
    login: Object.fromEntries(Object.entries(loginStatusMeta).map(([key, meta]) => [key, meta.label])),
    firewall: { open: '全部开放', closed: '未全部开放', unchecked: '未检查', error: '检查失败' },
    monitor: Object.fromEntries(Object.entries(monitorStatusMeta).map(([key, meta]) => [key, meta.label])),
    ip: { static: '静态公网 IP', dynamic: '动态公网 IP', none: '无公网 IP' }, system: { unknown: '系统未知' }, hardware: { unknown: '配置未知' },
  }
  const groupNames: Record<FilterKey, string> = { credential: '凭证', region: '地区', state: '设备状态', login: '登录状态', firewall: '防火墙', monitor: '监控状态', ip: 'IP 类型', system: '系统', hardware: '配置', used: '套餐使用占比', monthly: '月总流量', policy: '门限 / 策略' }
  const group = (key: FilterKey): FilterGroup => {
    const counts = facetCounts(data, filters, key)
    const values = [...new Set([...data.map((row) => filterValue(row, key)), ...(filters[key] !== 'all' ? [filters[key]] : [])])].sort()
    return { key, label: groupNames[key], value: filters[key], options: values.map((value) => ({ value, label: labels[key][value] || value, count: counts.get(value) || 0 })) }
  }
  const header = (title: string, keys: FilterKey[], searchable = false, sortable = false) => <ColumnFilter title={title} groups={keys.map(group)} onChange={setFilter}
    search={searchable ? filterName : undefined} onSearch={searchable ? setSearch : undefined}
    sort={sortable ? { value: trafficSort, options: trafficSortOptions, onChange: (value) => { setTrafficSort(value as TrafficSort); setPage(1) } } : undefined} />
  const selectableRows = visibleData.filter((row) => row.credential_id != null)
  const selected = selectableRows.filter((row) => selectedKeys.includes(rowKey(row)))
  const allResultsPageSize = Number.MAX_SAFE_INTEGER
  const pageSizes = [50, 100, 200, allResultsPageSize]
  const pagination = {
    current: Math.min(page, Math.max(1, Math.ceil(visibleData.length / pageSize))),
    pageSize,
    pageSizeOptions: pageSizes,
    showSizeChanger: {
      options: pageSizes.map((value) => ({
        value,
        label: value === allResultsPageSize ? '全部' : `${value} 条/页`,
      })),
    },
    showTotal: (total: number) => `共 ${total} 台`,
    onChange: (nextPage: number, nextPageSize: number) => {
      setPage(nextPageSize === pageSize ? nextPage : 1)
      setPageSize(nextPageSize)
    },
  }
  const changeFilter = (credential: number | 'all') => {
    setPage(1)
    setSelectedKeys([])
    setFilterRegion('all')
    setFilterName('')
    setFilterState('all'); setFilterFirewall('all'); setFilterMonitor('all'); setFilterIp('all'); setFilterSystem('all'); setFilterHardware('all')
    setFilterUsed('all'); setFilterMonthly('all'); setFilterPolicy('all')
    setFilterLogin('all')
    setFilterCred(credential)
  }
  const toggleRow = (row: Instance, checked: boolean) => {
    setSelectedKeys((keys) => checked ? [...keys, rowKey(row)] : keys.filter((key) => key !== rowKey(row)))
  }

  return (
    <PageContainer>
      {refreshError && <Alert type="warning" showIcon message={hasData ? `更新失败，已保留上次数据：${refreshError}` : refreshError} />}
      <SystemReset instance={resetModal} onClose={() => setResetModal(null)} onDone={() => void load(true)} />
      <PageHeader
        title="实例列表"
        subtitle="所有 AWS 账号下的 Lightsail 实例，以及节点绑定与自愈状态。"
        extra={<>
          <Button type="primary" onClick={() => navigate('/create')}>
            开通实例
          </Button>
          {loading && hasData && <Typography.Text type="secondary" style={{ fontSize: 12 }}>后台更新中，当前显示上次数据</Typography.Text>}
          <Button onClick={() => void load(true)} loading={manualRefresh}>
            刷新
          </Button>
        </>}
      />
      <SshTerminal instance={terminal} onClose={() => setTerminal(null)} />
      <FilterBar>
        <Segmented
          value={folderView ? 'folders' : 'list'}
          options={[
            { label: '列表视图', value: 'list' },
            { label: '凭证文件夹', value: 'folders' },
          ]}
          onChange={(value) => {
            setFolderView(value === 'folders')
            changeFilter('all')
          }}
        />
        {!folderRoot && <>
          <Select aria-label="凭证账号筛选" value={String(filterCred)} style={{ minWidth: 200, maxWidth: '100%' }} onChange={(value) => setFilter('credential', value)}
            options={[{ value: 'all', label: `全部凭证（${group('credential').options.reduce((sum, option) => sum + option.count, 0)} 台）` }, ...group('credential').options.map((option) => ({ value: option.value, label: `${option.label}（${option.count} 台）` }))]} />
          <Select aria-label="系统筛选" value={filterSystem} style={{ minWidth: 170, maxWidth: '100%' }} onChange={(value) => setFilter('system', value)}
            options={[{ value: 'all', label: '全部系统' }, ...group('system').options.map((option) => ({ value: option.value, label: `${option.label}（${option.count} 台）` }))]} />
        </>}
        {folderView && filterCred !== 'all' && <Space wrap>
          <Button icon={<ArrowLeftOutlined />} onClick={() => changeFilter('all')}>全部文件夹</Button>
          <Typography.Text strong>{activeFolder?.account_label || '凭证'} #{filterCred}</Typography.Text>
        </Space>}
      </FilterBar>

      {!folderRoot && <FilterBar>
        <Space wrap>
          <Button
            disabled={initialLoading || !selectableRows.length || selected.length === selectableRows.length}
            onClick={() => setSelectedKeys(selectableRows.map(rowKey))}
          >
            全选{hasFilters ? '筛选结果' : filterCred === 'all' ? '全部凭证' : '当前凭证'}（{selectableRows.length} 台）
          </Button>
          {user?.is_admin && <Button
            disabled={initialLoading || !selectableRows.some((row) => row.firewall_all_open === false)}
            onClick={() => setSelectedKeys(selectableRows.filter((row) => row.firewall_all_open === false).map(rowKey))}
          >选择未全部开放</Button>}
          <Typography.Text>已选 {selected.length} 台</Typography.Text>
          {!!selectedKeys.length && <Button type="link" onClick={() => setSelectedKeys([])}>清除选择</Button>}
          <BatchInstanceActions
            selected={selected}
            disabled={initialLoading || acting !== null}
            onUpdate={(instance, updates) => setData((current) => current.map((row) =>
              rowKey(row) === rowKey(instance) ? { ...row, ...updates } : row,
            ))}
            onUpdateMany={(updates) => {
              const byKey = new Map(updates.map(({ instance, changes }) => [rowKey(instance), changes]))
              setData((current) => current.map((row) => {
                const changes = byKey.get(rowKey(row))
                return changes ? { ...row, ...changes } : row
              }))
            }}
          />
        </Space>
      </FilterBar>}

      {!folderRoot && <Card size="small">
        <Space wrap size={[8, 4]}>
          <TrafficCycle />
          <Typography.Text strong>当前结果 {visibleData.length} 台 / 总设备 {data.length} 台</Typography.Text>
          {(Object.keys(groupNames) as FilterKey[]).filter((key) => filters[key] !== 'all').map((key) => <Tag key={key} closable onClose={() => setFilter(key, 'all')}>{groupNames[key]}：{labels[key][filters[key]] || filters[key]}</Tag>)}
          {!!nameQuery && <Tag closable onClose={() => setSearch('')}>搜索：{filterName}</Tag>}
          {(hasFilters || trafficSort !== 'default') && <Button size="small" onClick={() => { changeFilter('all'); setTrafficSort('default') }}>清除全部筛选</Button>}
          <Typography.Text type="secondary">表头点选即筛选，名称列可搜索。</Typography.Text>
        </Space>
        {isMobile && <Space wrap style={{ marginTop: 8 }}>
          {header('名称', [], true)}{header('地区', ['region'])}{header('状态', ['state'])}{header('配置', ['hardware'])}
          {header('公网 IP', ['ip'])}{header('登录状态', ['login'])}{header('防火墙', ['firewall'])}{header('本月已用', ['used'], false, true)}{header('月总流量', ['monthly'])}{header('门限 / 策略', ['policy'])}{header('实例 / 节点联动', ['monitor'])}
        </Space>}
      </Card>}

      {folderRoot ? (
        <Row gutter={[16, 16]}>
          {creds.map((credential) => (
            <Col key={credential.id} xs={24} sm={12} lg={8} xl={6}>
              <Button
                block
                size="large"
                icon={<FolderOutlined />}
                onClick={() => changeFilter(credential.id)}
                style={{ height: 'auto', minHeight: 62, whiteSpace: 'normal', textAlign: 'left', justifyContent: 'flex-start' }}
              >
                <span>
                  <strong>{credential.account_label || '凭证'} #{credential.id}</strong>
                  {credential.is_default && <Tag style={{ marginInlineStart: 8 }}>默认</Tag>}
                </span>
              </Button>
            </Col>
          ))}
        </Row>
      ) : isMobile ? (
        <List
          className="instance-mobile-list"
          loading={initialLoading}
          dataSource={visibleData}
          pagination={pagination}
          rowKey={rowKey}
          locale={{ emptyText: '暂无实例' }}
          renderItem={(row) => (
            <Card size="small" style={{ marginBottom: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <Space>
                  <Checkbox
                    aria-label={`选择 ${row.name}`}
                    disabled={row.credential_id == null}
                    checked={selectedKeys.includes(rowKey(row))}
                    onChange={(event) => toggleRow(row, event.target.checked)}
                  />
                  <Link to={detailPath(row)} style={{ fontSize: 16, fontWeight: 600 }}>{row.name}</Link>
                </Space>
                <Tag color={stateColor[row.state] || 'default'} style={{ marginInlineEnd: 0 }}>{row.state}</Tag>
              </div>
              <Typography.Text type="secondary" style={{ display: 'block', margin: '4px 0 8px' }}>
                {formatRegion(row.region)} · {accountLabel(row)}
              </Typography.Text>
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <div>配置：{renderHardware(row)}</div>
                <div>公网 IP：{renderIp(row)}</div>
                <div>本月已用：{renderUsedTraffic(row)}</div>
                <div>月总流量：{renderMonthlyTotal(row)}</div>
                <div>门限 / 策略：{renderTrafficPolicy(row)}</div>
                <div>防火墙：{renderFirewall(row)}</div>
                <div>登录状态：{renderLogin(row)}</div>
                {renderLinkage(row)}
              </Space>
              <div style={{ borderTop: '1px solid #f0f0f0', marginTop: 12, paddingTop: 12 }}>
                {renderActions(row)}
              </div>
            </Card>
          )}
        />
      ) : (
        <Card className="instance-table-compact">
          <ResizableTable<Instance>
            storageKey={`nodekeeper:instance-column-widths:v1:${user?.id}`}
            size="small"
            rowKey={rowKey}
            loading={initialLoading}
            dataSource={visibleData}
            pagination={pagination}
            rowSelection={{
              selectedRowKeys: selected.map(rowKey),
              onChange: setSelectedKeys,
              getCheckboxProps: (row) => ({
                disabled: row.credential_id == null,
                'aria-label': `选择 ${row.name}`,
              }),
            }}
            scroll={{ x: 'max-content' }}
            columns={[
              {
                key: 'name', title: header('名称', [], true),
                dataIndex: 'name',
                width: 170,
                render: (name: string, row) => (
                  <span className="instance-inline">
                    <Link to={detailPath(row)} title={name} className="instance-name">{name}</Link>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }} title={accountLabel(row)}>{accountLabel(row)}</Typography.Text>
                  </span>
                ),
              },
              {
                key: 'region', title: header('地区', ['region']),
                dataIndex: 'region',
                width: 160,
                render: (region: string) => formatRegion(region),
              },
              {
                key: 'state', title: header('状态', ['state']),
                dataIndex: 'state',
                width: 100,
                render: (state: string) => <Tag color={stateColor[state] || 'default'}>{state}</Tag>,
              },
              { key: 'hardware', title: header('配置', ['hardware']), width: 90, render: (_, row) => renderHardware(row) },
              { key: 'ip', title: header('公网 IP', ['ip']), width: 170, render: (_, row) => renderIp(row) },
              { key: 'login', title: header('登录状态', ['login']), width: 175, render: (_, row) => renderLogin(row) },
              { key: 'firewall', title: header('防火墙', ['firewall']), width: 130, render: (_, row) => renderFirewall(row) },
              { key: 'used', title: header('本月已用', ['used'], false, true), width: 185, render: (_, row) => renderUsedTraffic(row) },
              { key: 'monthly', title: header('月总流量', ['monthly']), width: 130, render: (_, row) => renderMonthlyTotal(row) },
              { key: 'policy', title: header('门限 / 策略', ['policy']), width: 330, render: (_, row) => renderTrafficPolicy(row) },
              { key: 'monitor', title: header('实例 / 节点联动', ['monitor']), width: 210, render: (_, row) => renderLinkage(row) },
              { title: '操作', key: 'actions', fixed: 'right', width: 235, render: (_, row) => renderActions(row) },
            ]}
          />
        </Card>
      )}

      <Modal
        title={limitModal ? `限额与超限策略 - ${limitModal.name}` : '设置'}
        open={!!limitModal}
        onCancel={() => setLimitModal(null)}
        onOk={async () => {
          if (!limitModal) return
          const values = await limitForm.validateFields()
          try {
            const res = await api.patch<Instance>(
              `/instances/${limitModal.region}/${limitModal.name}/settings`,
              values,
              { params: { credential_id: limitModal.credential_id || undefined } },
            )
            message.success('已保存')
            setLimitModal(null)
            setData((prev) => prev.map((row) => (row === limitModal ? res.data : row)))
          } catch (err) {
            message.error(getErrorMessage(err))
          }
        }}
      >
        <Form form={limitForm} layout="vertical">
          <Form.Item
            name="monthly_limit_gb"
            label="月流量限额（GB）"
            tooltip="基于 NetworkIn+Out 估算。清空表示不单独限制。"
          >
            <InputNumber min={0} step={1} style={{ width: '100%' }} placeholder="例如 1024" />
          </Form.Item>
          <Form.Item
            name="auto_stop_on_limit"
            label="超限后自动关机"
            valuePropName="checked"
            extra="默认关闭：仅告警。勾选后，采集任务发现超限且实例运行中时会自动 stop。"
          >
            <Switch checkedChildren="开启" unCheckedChildren="仅告警" />
          </Form.Item>
          <Form.Item name="note" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={replaceModal ? `一键换机 - ${replaceModal.name}` : '一键换机'}
        open={!!replaceModal}
        okText="下一步：再次确认"
        okButtonProps={{ danger: true }}
        onCancel={() => {
          setReplaceModal(null)
          replaceForm.resetFields()
        }}
        onOk={() => confirmReplace()}
      >
        {replaceModal ? (
          <>
            <Card size="small" style={{ marginBottom: 16 }}>
              <Typography.Text strong>老机规格</Typography.Text>
              <div>区域：{formatRegion(replaceModal.region)}</div>
              <div>套餐：{replaceModal.bundle_id || '-'}</div>
              <div>镜像：{replaceModal.blueprint_name || replaceModal.blueprint_id || '-'}</div>
            </Card>
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message="换机前请确认"
              description={
                <ul style={{ margin: '8px 0 0', paddingLeft: 20 }}>
                  <li>新机会产生新的费用。</li>
                  <li>老机只会被停止，不会删除；确认新机稳定后需你手动删除老机以释放静态 IP。</li>
                  <li>客户端订阅中的节点地址会更新为新 IP。</li>
                </ul>
              }
            />
            <Form form={replaceForm} layout="vertical">
              <Form.Item
                name="new_instance_name"
                label="新实例名称"
                rules={[
                  { required: true, message: '请输入新实例名称' },
                  {
                    pattern: /^[a-zA-Z0-9][a-zA-Z0-9-]*$/,
                    message: '只能使用字母、数字和连字符，并以字母或数字开头',
                  },
                  { max: 64, message: '实例名称不能超过 64 个字符' },
                ]}
              >
                <Input maxLength={64} />
              </Form.Item>
              <Form.Item name="target_region" label="目标区域（留空则与老机相同）">
                <Input placeholder={replaceModal.region} />
              </Form.Item>
              <Form.Item name="bundle_id" label="新机套餐（留空则克隆老机）">
                <Input placeholder={replaceModal.bundle_id || undefined} />
              </Form.Item>
              <Form.Item
                name="ready_timeout_minutes"
                label="等待新机就绪的最长时间（分钟）"
                extra="新机靠开机脚本装好服务才会监听端口。REALITY 通常 2–3 分钟，要签证书的可能更久。超时会回滚，老机保持运行。"
              >
                <InputNumber min={1} max={15} style={{ width: 160 }} />
              </Form.Item>
              {replaceModal.startup_script_source ? null : (
                <>
                  <Alert
                    type="error"
                    showIcon
                    style={{ marginBottom: 12 }}
                    message="这台实例没有任何开机脚本"
                    description="本实例没有自己的脚本，全局默认模板也没有设置。新机会是一台空机器，不会监听任何端口，换机默认会被拒绝。请先到「面板与集成 → 开机脚本模板」设置。"
                  />
                  <Form.Item name="allow_empty_startup_script" valuePropName="checked">
                    <Checkbox>仍然继续（我清楚新机会是空机器）</Checkbox>
                  </Form.Item>
                </>
              )}
            </Form>
          </>
        ) : null}
      </Modal>

      <Modal
        title={deleteModal ? `删除实例 - ${deleteModal.name}` : '删除实例'}
        open={!!deleteModal}
        okText="确认删除"
        okButtonProps={{ danger: true, loading: Boolean(deleteModal && acting?.endsWith(':delete')) }}
        onCancel={() => setDeleteModal(null)}
        onOk={async () => {
          if (!deleteModal) return
          await runAction(deleteModal, 'delete', deletePanelAction)
          setDeleteModal(null)
        }}
      >
        <Alert
          type="warning"
          showIcon
          message="实例及关联静态 IP 将被删除，操作不可恢复"
          style={{ marginBottom: 16 }}
        />
        {deleteModal?.xiaov2board_node_id ? (
          <>
            <Typography.Paragraph>
              此实例绑定了节点 {deleteModal.xiaov2board_node_type}#{deleteModal.xiaov2board_node_id}，请选择节点处理方式：
            </Typography.Paragraph>
            <Radio.Group
              value={deletePanelAction}
              onChange={(event) => setDeletePanelAction(event.target.value)}
            >
              <Space direction="vertical">
                <Radio value="disable">停用面板节点（推荐，可恢复）</Radio>
                <Radio value="delete">同时删除面板节点</Radio>
                <Radio value="keep">保留面板节点</Radio>
              </Space>
            </Radio.Group>
          </>
        ) : (
          <Typography.Text type="secondary">此实例未绑定面板节点。</Typography.Text>
        )}
      </Modal>
    </PageContainer>
  )
}
