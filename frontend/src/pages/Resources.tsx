import { Alert, Button, Card, Collapse, Input, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import dayjs from 'dayjs'
import api, { getErrorMessage, type CredentialItem, type CredentialOut } from '../api/client'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'
import { formatRegion } from '../utils/regions'

interface Resource {
  service: string
  kind: string
  region: string
  resource_id: string
  name: string
  state: string | null
  public_ip: string | null
  arn: string | null
  created_at: string | null
}
interface QueryError {
  service: string
  operation: string
  region: string
  code: string
  message: string
}
interface Inventory {
  items: Resource[]
  errors: QueryError[]
  scanned_at: string
  regions: string[]
  successful_queries: number
  total_queries: number
}

export default function ResourcesPage() {
  const [credentials, setCredentials] = useState<CredentialItem[]>([])
  const [credentialId, setCredentialId] = useState<number>()
  const [regions, setRegions] = useState<string[]>([])
  const [region, setRegion] = useState('all')
  const [service, setService] = useState('all')
  const [keyword, setKeyword] = useState('')
  const [loadingCredentials, setLoadingCredentials] = useState(true)
  const [loadingRegions, setLoadingRegions] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [regionError, setRegionError] = useState('')
  const [result, setResult] = useState<Inventory | null>(null)

  useEffect(() => {
    void api.get<CredentialOut>('/credentials').then(({ data }) => {
      const items = data.items || []
      setCredentials(items)
      setCredentialId(items.find((item) => item.is_default)?.id || items[0]?.id)
    }).catch((reason) => message.error(getErrorMessage(reason)))
      .finally(() => setLoadingCredentials(false))
  }, [])

  useEffect(() => {
    if (!credentialId) return
    let active = true
    setLoadingRegions(true)
    setRegions([])
    setRegionError('')
    setRegion('all')
    setResult(null)
    setService('all')
    setKeyword('')
    void api.get<string[]>('/resources/regions', { params: { credential_id: credentialId } })
      .then(({ data }) => { if (active) setRegions(data) })
      .catch((reason) => { if (active) setRegionError(getErrorMessage(reason)) })
      .finally(() => { if (active) setLoadingRegions(false) })
    return () => { active = false }
  }, [credentialId])

  const scan = async () => {
    if (!credentialId) return
    setScanning(true)
    setResult(null)
    setService('all')
    setKeyword('')
    try {
      const response = await api.get<Inventory>('/resources', {
        params: { credential_id: credentialId, ...(region === 'all' ? {} : { region }) },
        timeout: 600000,
      })
      setResult(response.data)
    } catch (reason) {
      message.error(getErrorMessage(reason), 8)
    } finally {
      setScanning(false)
    }
  }

  const query = keyword.trim().toLowerCase()
  const rows = (result?.items || []).filter((row) =>
    (service === 'all' || row.service === service) &&
    (!query || [row.name, row.resource_id, row.public_ip, row.arn].some((value) => value?.toLowerCase().includes(query))),
  )
  const serviceNames = [...new Set(result?.items.map((row) => row.service) || [])].sort()

  return <PageContainer>
    <PageHeader title="AWS 资源盘点" subtitle="按凭证读取 AWS 中的资源，包含在控制台或其他工具中创建的资源。" />
    <Alert type="info" showIcon
      message="查询范围"
      description="覆盖 EC2 实例、EBS 磁盘和快照、弹性 IP、RDS 实例与数据库集群、S3 通用存储桶，以及 Lightsail 实例、静态 IP、磁盘、快照、数据库和负载均衡。"
      style={{ marginBottom: 16 }}
    />
    {!loadingCredentials && !credentials.length && <Alert type="info" message={<Link to="/credentials">请先添加 AWS 凭证</Link>} />}
    <FilterBar>
      <Select aria-label="盘点凭证" style={{ minWidth: 200 }} value={credentialId}
        loading={loadingCredentials} disabled={scanning}
        placeholder="选择 AWS 凭证" onChange={setCredentialId}
        options={credentials.map((item) => ({ value: item.id, label: `${item.account_label || '凭证'} #${item.id}` }))}
      />
      <Select aria-label="盘点地区" style={{ minWidth: 250 }} value={region}
        loading={loadingRegions} disabled={scanning || loadingRegions} onChange={(value) => {
          setRegion(value)
          setResult(null)
        }}
        showSearch optionFilterProp="label"
        options={[
          { value: 'all', label: '全部已启用地区' },
          ...regions.map((name) => ({ value: name, label: `${formatRegion(name)} · ${name}` })),
        ]}
      />
      <Button type="primary" loading={scanning} disabled={!credentialId || loadingRegions} onClick={() => void scan()}>
        开始盘点
      </Button>
    </FilterBar>
    {regionError && <Alert showIcon type="warning" message={regionError} style={{ marginBottom: 16 }} />}
    {scanning && <Alert showIcon type="info" message="正在读取 AWS 资源，跨地区查询可能需要几分钟。" style={{ marginBottom: 16 }} />}
    {result && <>
      <Alert showIcon type={result.errors.length ? 'warning' : 'success'}
        message={`发现 ${result.items.length} 项资源 · 已查询 ${result.regions.length} 个地区 · ${result.successful_queries}/${result.total_queries} 项查询成功`}
        description={`查询于 ${dayjs(result.scanned_at).format('YYYY-MM-DD HH:mm:ss')}${result.errors.length ? '。部分查询失败，请展开下方记录核对覆盖范围。' : ''}`}
        style={{ marginBottom: 16 }}
      />
      {!!result.errors.length && <Collapse style={{ marginBottom: 16 }} items={[{
        key: 'errors',
        label: `查询失败记录（${result.errors.length}）`,
        children: <Table<QueryError> size="small" dataSource={result.errors} rowKey={(row) => `${row.service}/${row.region}/${row.operation}`}
          pagination={{ pageSize: 10 }} scroll={{ x: 'max-content' }}
          columns={[
            { title: '服务', dataIndex: 'service' },
            { title: '地区', dataIndex: 'region' },
            { title: '查询操作', dataIndex: 'operation' },
            { title: '原因', render: (_, row) => `${row.message}（${row.code}）` },
          ]}
        />,
      }]} />}
    </>}
    <Card>
      <Space wrap style={{ marginBottom: 16 }}>
        <Select aria-label="资源服务筛选" style={{ width: 170 }} value={service} onChange={setService}
          options={[{ value: 'all', label: '全部服务' }, ...serviceNames.map((name) => ({ value: name, label: name.toUpperCase() }))]}
        />
        <Input.Search aria-label="搜索资源" placeholder="名称、资源 ID、IP 或 ARN" allowClear
          style={{ width: 300 }} value={keyword} onChange={(event) => setKeyword(event.target.value)} />
      </Space>
      <Table<Resource>
        loading={scanning}
        dataSource={rows}
        rowKey={(row) => `${row.service}/${row.kind}/${row.region}/${row.resource_id}`}
        pagination={{ defaultPageSize: 50, pageSizeOptions: [50, 100, 200], showSizeChanger: true, showTotal: (total) => `共 ${total} 项` }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: result ? '当前筛选没有可显示的资源' : '选择凭证后开始盘点' }}
        columns={[
          { title: '服务', dataIndex: 'service', render: (value: string) => <Tag>{value.toUpperCase()}</Tag> },
          { title: '资源类型', dataIndex: 'kind' },
          { title: '名称', render: (_, row) => row.service === 'lightsail' && row.kind === 'Lightsail 实例'
            ? <Link to={`/instances/${row.region}/${encodeURIComponent(row.resource_id)}?credential_id=${credentialId}`}>{row.name}</Link>
            : row.name },
          { title: '资源 ID', dataIndex: 'resource_id', render: (value: string) => <Typography.Text copyable>{value}</Typography.Text> },
          { title: '地区', dataIndex: 'region', render: (value: string) => formatRegion(value) },
          { title: '状态', dataIndex: 'state', render: (value: string | null) => value || '-' },
          { title: '公网 IP', dataIndex: 'public_ip', render: (value: string | null) => value || '-' },
          { title: '创建时间', dataIndex: 'created_at', render: (value: string | null) => value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '-' },
        ]}
      />
    </Card>
  </PageContainer>
}
