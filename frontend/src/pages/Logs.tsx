import { Button, Card, DatePicker, Input, Pagination, Select, Space, Table, Tag, Typography, message } from 'antd'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'
import { useEffect, useState } from 'react'
import dayjs, { type Dayjs } from 'dayjs'
import api, { OperationLog, OperationLogList, getErrorMessage } from '../api/client'
import {
  actionMeta,
  operationActionOptions,
  operationStatusMeta,
  statusMeta,
} from '../utils/operationLogs'
import { formatRegion } from '../utils/regions'

const { RangePicker } = DatePicker

export default function LogsPage() {
  const [logs, setLogs] = useState<OperationLog[]>([])
  const [loading, setLoading] = useState(false)
  const [total, setTotal] = useState(0)
  const [limit, setLimit] = useState(50)
  const [offset, setOffset] = useState(0)
  const [action, setAction] = useState<string>()
  const [status, setStatus] = useState<string>()
  const [keyword, setKeyword] = useState('')
  const [timeRange, setTimeRange] = useState<[Dayjs | null, Dayjs | null] | null>(null)

  const load = async (nextOffset = offset, nextLimit = limit) => {
    setLoading(true)
    try {
      const res = await api.get<OperationLogList>('/logs/operations', {
        params: {
          action,
          status,
          keyword: keyword.trim() || undefined,
          start_time: timeRange?.[0]?.toISOString(),
          end_time: timeRange?.[1]?.toISOString(),
          limit: nextLimit,
          offset: nextOffset,
        },
      })
      setLogs(res.data.items)
      setTotal(res.data.total)
      setLimit(res.data.limit)
      setOffset(res.data.offset)
    } catch (err) {
      message.error(getErrorMessage(err, '读取操作日志失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load(0, 50)
  }, [])

  return (
    <PageContainer>
      <PageHeader title="操作日志" subtitle="开通、换 IP、绑定、自愈与面板操作的完整记录。" />
      <FilterBar>
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部动作"
          style={{ width: 190 }}
          value={action}
          onChange={setAction}
          options={operationActionOptions}
        />
        <Select
          allowClear
          placeholder="全部状态"
          style={{ width: 160 }}
          value={status}
          onChange={setStatus}
          options={Object.entries(operationStatusMeta).map(([value, meta]) => ({
            value,
            label: meta.label,
          }))}
        />
        <RangePicker
          showTime
          value={timeRange}
          onChange={(value) => setTimeRange(value as [Dayjs | null, Dayjs | null] | null)}
        />
        <Input.Search
          allowClear
          placeholder="搜索动作、区域、目标或消息"
          style={{ width: 280 }}
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          onSearch={() => void load(0, limit)}
        />
        <Button type="primary" onClick={() => void load(0, limit)}>查询</Button>
      </FilterBar>
      <Card>
      <Table<OperationLog>
        rowKey="id"
        loading={loading}
        dataSource={logs}
        pagination={false}
        scroll={{ x: 1000 }}
        columns={[
          {
            title: '时间',
            width: 180,
            render: (_, row) => dayjs(row.created_at).format('YYYY-MM-DD HH:mm:ss'),
          },
          {
            title: '动作',
            dataIndex: 'action',
            width: 160,
            render: (value: string) => {
              const meta = actionMeta(value)
              return <Tag color={meta.color}>{meta.label}</Tag>
            },
          },
          {
            title: '区域',
            dataIndex: 'region',
            width: 180,
            render: (value: string | null) => value ? formatRegion(value) : '-',
          },
          { title: '目标', dataIndex: 'target', width: 180, render: (value) => value || '-' },
          {
            title: '状态',
            dataIndex: 'status',
            width: 130,
            render: (value: string) => {
              const meta = statusMeta(value)
              return <Tag color={meta.color}>{meta.label}</Tag>
            },
          },
          { title: '消息', dataIndex: 'message', render: (value) => value || '-' },
        ]}
      />
      <Pagination
        current={Math.floor(offset / limit) + 1}
        pageSize={limit}
        total={total}
        showSizeChanger
        showTotal={(count) => `共 ${count} 条`}
        onChange={(page, pageSize) => void load((page - 1) * pageSize, pageSize)}
        style={{ marginTop: 16, textAlign: 'right' }}
      />
      </Card>
    </PageContainer>
  )
}
