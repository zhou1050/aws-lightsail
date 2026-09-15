import { Button, Card, InputNumber, Select, Space, Table, Tag, Typography, message } from 'antd'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'
import { useEffect, useState } from 'react'
import dayjs from 'dayjs'
import api, { EntryPoint, EntryProbeLog, getErrorMessage } from '../api/client'

export default function EntryLogsPage() {
  const [entries, setEntries] = useState<EntryPoint[]>([])
  const [logs, setLogs] = useState<EntryProbeLog[]>([])
  const [loading, setLoading] = useState(false)
  const [entryId, setEntryId] = useState<number>()
  const [event, setEvent] = useState<string>()
  const [level, setLevel] = useState<string>()
  const [retentionHours, setRetentionHours] = useState(72)

  const load = async () => {
    setLoading(true)
    try {
      const res = await api.get<EntryProbeLog[]>('/entries/logs', { params: { entry_id: entryId, event, level, limit: 300 } })
      setLogs(res.data)
    } catch (err) {
      message.error(getErrorMessage(err, '读取探活日志失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void api.get<EntryPoint[]>('/entries').then((res) => setEntries(res.data))
    void api.get<{ log_retention_hours: number }>('/entries/settings')
      .then((res) => setRetentionHours(res.data.log_retention_hours))
    void load()
  }, [])

  const saveRetention = async () => {
    try {
      await api.put('/entries/settings', { log_retention_hours: retentionHours })
      message.success('日志保留期已保存')
    } catch (err) {
      message.error(getErrorMessage(err, '保存日志保留期失败'))
    }
  }

  return (
    <PageContainer>
      <PageHeader
        title="探活日志"
        subtitle="入口池 DNS 解析、TCP 探活与入口切换记录。"
        extra={<Space>
          <Typography.Text>日志保留</Typography.Text>
          <InputNumber min={1} max={8760} value={retentionHours} onChange={(value) => setRetentionHours(value || 72)} addonAfter="小时" style={{ width: 150 }} />
          <Button onClick={() => void saveRetention()}>保存保留期</Button>
        </Space>}
      />
      <FilterBar>
        <Select allowClear placeholder="全部入口" style={{ width: 200 }} value={entryId} onChange={setEntryId} options={entries.map((item) => ({ value: item.id, label: item.name }))} />
        <Select allowClear placeholder="全部事件" style={{ width: 180 }} value={event} onChange={setEvent} options={['dns_resolve', 'tcping', 'entry_added', 'entry_removed', 'all_unavailable', 'failover'].map((value) => ({ value, label: value }))} />
        <Select allowClear placeholder="全部级别" style={{ width: 140 }} value={level} onChange={setLevel} options={['info', 'warn', 'error'].map((value) => ({ value, label: value }))} />
        <Button type="primary" onClick={() => void load()}>查询</Button>
      </FilterBar>
      <Card>
      <Table<EntryProbeLog>
        rowKey="id"
        loading={loading}
        dataSource={logs}
        pagination={{ pageSize: 30 }}
        columns={[
          { title: '时间', width: 180, render: (_, row) => dayjs(row.created_at).format('YYYY-MM-DD HH:mm:ss') },
          { title: '入口', width: 160, render: (_, row) => row.entry_name || (row.entry_id ? `#${row.entry_id}` : '已删除入口') },
          { title: '事件', dataIndex: 'event', width: 150 },
          { title: '级别', dataIndex: 'level', width: 100, render: (value) => <Tag color={value === 'error' ? 'red' : value === 'warn' ? 'orange' : 'blue'}>{value}</Tag> },
          { title: '摘要', dataIndex: 'summary' },
        ]}
      />
      </Card>
    </PageContainer>
  )
}
