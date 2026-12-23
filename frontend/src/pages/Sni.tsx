import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'
import { useCallback, useEffect, useState } from 'react'
import api, { getErrorMessage, type SniBatchResult, type SniEntry } from '../api/client'
import StatusDot from '../components/StatusDot'
import { sniGuidance } from '../utils/sniGuidance'

function checkDot(value: boolean | null, positiveLabel: string, negativeLabel: string) {
  if (value == null) return <StatusDot color="default" label="未检测" />
  return <StatusDot color={value ? 'green' : 'red'} label={value ? positiveLabel : negativeLabel} />
}

function qualification(entry: SniEntry) {
  if (!entry.last_checked_at) return <Tag>待检测</Tag>
  if (entry.check_error) return <Tag color="warning">检测失败</Tag>
  if (entry.qualification_status === 'qualified') return <Tag color="success">合格可用</Tag>
  if (entry.qualification_status === 'cn_unverified') return <Tag color="warning">大陆可达性未验证</Tag>
  if (entry.qualification_status === 'unverified') return <Tag>未验证</Tag>
  return <Tag color="error">不合格</Tag>
}

function formatTime(value?: string | null) {
  return value ? new Date(value).toLocaleString() : '待检测'
}

const batchStatusLabels: Record<SniBatchResult['status'], string> = {
  added: '已提交',
  skipped: '已跳过',
  invalid: '无效',
  deleted: '已删除',
  failed: '失败',
}

export default function SniPage() {
  const [entries, setEntries] = useState<SniEntry[]>([])
  const [loading, setLoading] = useState(false)
  const [checkingId, setCheckingId] = useState<number | null>(null)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchAction, setBatchAction] = useState<string | null>(null)
  const [batchCnValue, setBatchCnValue] = useState<'unknown' | 'reachable' | 'blocked'>('unknown')
  const [batchResults, setBatchResults] = useState<SniBatchResult[]>([])
  const [qualificationFilter, setQualificationFilter] = useState('all')
  const [keywordFilter, setKeywordFilter] = useState('')
  const [addOpen, setAddOpen] = useState(false)
  const [addForm] = Form.useForm()

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.get<SniEntry[]>('/sni', {
        params: {
          qualification: qualificationFilter === 'all' ? undefined : qualificationFilter,
          keyword: keywordFilter || undefined,
        },
      })
      setEntries(res.data)
    } catch (err) {
      message.error(getErrorMessage(err, '读取 SNI 库失败'))
    } finally {
      setLoading(false)
    }
  }, [keywordFilter, qualificationFilter])

  useEffect(() => {
    setSelectedIds([])
    void load()
  }, [load])

  async function addEntry(values: { domains: string; note?: string }) {
    try {
      const domains = values.domains.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)
      const response = await api.post<SniBatchResult[]>('/sni/batch', {
        domains,
        note: values.note,
      })
      setBatchResults(response.data)
      const added = response.data.filter((item) => item.status === 'added').length
      if (added > 0) message.info(`已提交 ${added} 个域名，正在后台检测`)
      setAddOpen(false)
      addForm.resetFields()
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '添加失败'))
    }
  }

  async function batchCheck() {
    if (!selectedIds.length) return
    setBatchAction('check')
    try {
      const response = await api.post<SniBatchResult[]>('/sni/batch/check', { ids: selectedIds })
      setBatchResults(response.data)
      message.info('已提交，正在后台检测')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '批量校验提交失败'))
    } finally {
      setBatchAction(null)
    }
  }

  async function batchMarkCnReachability() {
    if (!selectedIds.length) return
    setBatchAction('cn-reachable')
    try {
      const response = await api.patch<SniBatchResult[]>('/sni/batch/cn-reachable', {
        ids: selectedIds,
        cn_reachable: batchCnValue === 'unknown' ? null : batchCnValue === 'reachable',
      })
      setBatchResults(response.data)
      message.success('批量标记完成')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '批量标记失败'))
    } finally {
      setBatchAction(null)
    }
  }

  async function batchDelete() {
    if (!selectedIds.length) return
    setBatchAction('delete')
    try {
      const response = await api.post<SniBatchResult[]>('/sni/batch/delete', { ids: selectedIds })
      setBatchResults(response.data)
      setSelectedIds(response.data.filter((item) => item.status !== 'deleted' && item.id).map((item) => Number(item.id)))
      const failed = response.data.filter((item) => item.status !== 'deleted').length
      if (failed) message.warning('批量删除完成，部分条目未删除')
      else message.success('批量删除完成')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '批量删除请求失败'))
    } finally {
      setBatchAction(null)
    }
  }

  async function checkEntry(id: number) {
    setCheckingId(id)
    try {
      await api.post(`/sni/${id}/check`)
      message.success('校验完成')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '校验失败'))
    } finally {
      setCheckingId(null)
    }
  }

  async function setCnReachability(id: number, value: 'unknown' | 'reachable' | 'blocked') {
    try {
      await api.patch(`/sni/${id}/cn-reachable`, {
        cn_reachable: value === 'unknown' ? null : value === 'reachable',
      })
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '更新失败'))
    }
  }

  async function deleteEntry(id: number) {
    try {
      await api.delete(`/sni/${id}`)
      message.success('已删除')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '删除失败'))
    }
  }

  const columns = [
    {
      title: '域名',
      dataIndex: 'domain',
      render: (domain: string, row: SniEntry) => (
        <Space size={5}>
          <Typography.Text copyable>{domain}</Typography.Text>
          {qualification(row)}
          {row.note && <Typography.Text type="secondary" ellipsis={{ tooltip: row.note }} style={{ maxWidth: 96 }}>{row.note}</Typography.Text>}
          {row.check_error && <Typography.Text type="danger" title={row.check_error}>检测失败</Typography.Text>}
        </Space>
      ),
    },
    { title: 'TLS 1.3', render: (_: unknown, row: SniEntry) => checkDot(row.tls13_ok, '通过', '不支持') },
    { title: 'HTTP/2', render: (_: unknown, row: SniEntry) => checkDot(row.http2_ok, '通过', '不支持') },
    {
      title: '跳转',
      render: (_: unknown, row: SniEntry) => row.is_redirect == null
        ? <StatusDot color="default" label="未验证" />
        : <StatusDot color={row.is_redirect ? 'red' : 'green'} label={row.is_redirect ? '跨域跳转' : '无跨域跳转'} />,
    },
    { title: 'OCSP', render: (_: unknown, row: SniEntry) => checkDot(row.ocsp_stapling, '有装订', '无装订') },
    {
      title: '证书链',
      render: (_: unknown, row: SniEntry) => (
        <Space size={5}>
          {checkDot(row.chain_valid, '可信', '不可信')}
          {row.chain_valid === false && row.chain_issue && (
            <Typography.Text type="danger" title={row.chain_issue}>查看原因</Typography.Text>
          )}
        </Space>
      ),
    },
    {
      title: '证书有效期',
      render: (_: unknown, row: SniEntry) => row.cert_expires_at
        ? <StatusDot
            color={new Date(row.cert_expires_at).getTime() > Date.now() ? 'green' : 'red'}
            label={new Date(row.cert_expires_at).toLocaleDateString()}
          />
        : <StatusDot color="default" label="未验证" />,
    },
    {
      title: '本机可达',
      render: (_: unknown, row: SniEntry) => (
        <Space size={5}>
          {checkDot(row.reachable_from_host, '可达', '不可达')}
          {row.latency_ms != null && <Typography.Text type="secondary">{Math.round(row.latency_ms)} ms</Typography.Text>}
        </Space>
      ),
    },
    {
      title: '大陆可达性',
      render: (_: unknown, row: SniEntry) => (
        <Select
          size="small"
          value={row.cn_reachable == null ? 'unknown' : row.cn_reachable ? 'reachable' : 'blocked'}
          style={{ width: 110 }}
          onChange={(value: 'unknown' | 'reachable' | 'blocked') => void setCnReachability(row.id, value)}
          options={[
            { value: 'unknown', label: '未验证' },
            { value: 'reachable', label: '可访问' },
            { value: 'blocked', label: '不可访问' },
          ]}
        />
      ),
    },
    { title: '最后校验', render: (_: unknown, row: SniEntry) => formatTime(row.last_checked_at) },
    {
      title: '操作',
      render: (_: unknown, row: SniEntry) => (
        <Space>
          <Button size="small" loading={checkingId === row.id} onClick={() => void checkEntry(row.id)}>校验</Button>
          <Popconfirm title="确定从库中删除？" onConfirm={() => void deleteEntry(row.id)}>
            <Button size="small" danger>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <PageContainer>
      <PageHeader
        title="SNI 库"
        subtitle="REALITY 伪装目标体检库：独立的域名质量检查工具，不会改动任何节点配置。"
        extra={<Button type="primary" onClick={() => setAddOpen(true)}>添加域名</Button>}
      />
      <Alert
        type="info"
        showIcon
        message="REALITY dest / serverNames 伪装目标选择标准"
        description={<ul style={{ marginBottom: 0 }}>{sniGuidance.map((item) => <li key={item}>{item}</li>)}</ul>}
      />
      {batchResults.length > 0 && (
        <Alert
          closable
          onClose={() => setBatchResults([])}
          type={batchResults.some((item) => item.status === 'failed' || item.status === 'invalid') ? 'warning' : 'success'}
          showIcon
          message="批量操作结果"
          description={
            <Space direction="vertical" size={2}>
              {batchResults.map((item, index) => (
                <span key={`${item.domain || item.id}-${index}`}>
                  {item.domain || `#${item.id}`}：{batchStatusLabels[item.status]} — {item.reason}
                </span>
              ))}
            </Space>
          }
        />
      )}
      <Alert
        type="warning"
        showIcon
        message="程序不会生成候选域名，也不会自动判断大陆可达性；只有自动项全通过且人工标记为可访问时，才显示为合格可用。"
      />
      <FilterBar>
        <Select
          value={qualificationFilter}
          style={{ width: 190 }}
          onChange={setQualificationFilter}
          options={[
            { value: 'all', label: '全部合格状态' },
            { value: 'qualified', label: '合格' },
            { value: 'cn_unverified', label: '大陆可达性未验证' },
            { value: 'unqualified', label: '不合格' },
            { value: 'pending', label: '待检测' },
          ]}
        />
        <Input.Search
          allowClear
          placeholder="搜索域名或备注"
          style={{ width: 240 }}
          onSearch={(value) => setKeywordFilter(value.trim())}
          onChange={(event) => {
            if (!event.target.value) setKeywordFilter('')
          }}
        />
      </FilterBar>
      <Card title="用户维护的域名">
        <Table<SniEntry>
          className="sni-compact-table"
          size="small"
          rowKey="id"
          loading={loading}
          dataSource={entries}
          columns={columns}
          rowSelection={{
            selectedRowKeys: selectedIds,
            preserveSelectedRowKeys: true,
            onChange: (keys) => setSelectedIds(keys.map(Number)),
          }}
          scroll={{ x: 1350 }}
        />
        <Space style={{ marginTop: 16 }} wrap>
          <Typography.Text>已选择 {selectedIds.length} 条</Typography.Text>
          <Button
            disabled={!entries.length || selectedIds.length === entries.length}
            onClick={() => setSelectedIds(entries.map((entry) => entry.id))}
          >
            选中当前筛选结果全部 {entries.length} 条
          </Button>
          <Button disabled={!selectedIds.length} onClick={() => setSelectedIds([])}>
            清空选择
          </Button>
          <Button disabled={!selectedIds.length} loading={batchAction === 'check'} onClick={() => void batchCheck()}>
            批量校验
          </Button>
          <Select
            value={batchCnValue}
            style={{ width: 130 }}
            onChange={setBatchCnValue}
            options={[
              { value: 'unknown', label: '标记：未验证' },
              { value: 'reachable', label: '标记：可访问' },
              { value: 'blocked', label: '标记：不可访问' },
            ]}
          />
          <Popconfirm
            title={`确认批量标记选中的 ${selectedIds.length} 条 SNI？`}
            description="选择可跨分页；本次只影响上方明确选中的条目。"
            disabled={!selectedIds.length}
            onConfirm={() => void batchMarkCnReachability()}
          >
            <Button disabled={!selectedIds.length} loading={batchAction === 'cn-reachable'}>
              批量标记
            </Button>
          </Popconfirm>
          <Popconfirm
            title={`确认删除选中的 ${selectedIds.length} 条 SNI？`}
            description="选择可跨分页；仅删除上方明确选中的条目。"
            disabled={!selectedIds.length}
            onConfirm={() => void batchDelete()}
          >
            <Button danger disabled={!selectedIds.length} loading={batchAction === 'delete'}>批量删除</Button>
          </Popconfirm>
        </Space>
      </Card>

      <Modal title="添加 SNI" open={addOpen} onCancel={() => setAddOpen(false)} onOk={() => addForm.submit()}>
        <Form form={addForm} layout="vertical" onFinish={(values) => void addEntry(values)}>
          <Form.Item name="domains" label="域名（每行一个，最多 50 个）" rules={[{ required: true, message: '请输入域名' }]}>
            <Input.TextArea rows={10} placeholder={'example.com\nexample.net'} />
          </Form.Item>
          <Form.Item name="note" label="备注"><Input /></Form.Item>
        </Form>
      </Modal>
    </PageContainer>
  )
}
