import { Alert, Card, Col, Empty, Row, Segmented, Space, Spin, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import dayjs from 'dayjs'
import api, { getErrorMessage, type Instance } from '../api/client'

type Point = { timestamp: string; cpu_percent?: number; network_in_bytes?: number; network_out_bytes?: number; disk_read_bytes?: number; disk_write_bytes?: number }
export default function InstancePerformance({ instance }: { instance: Instance }) {
  const [hours, setHours] = useState(24)
  const [data, setData] = useState<{ points: Point[]; errors: Record<string, string>; period_seconds: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    let active = true; setLoading(true); setError(null); setData(null)
    void api.get(`/performance/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}`, { params: { hours, credential_id: instance.credential_id }, timeout: 90000 })
      .then((response) => { if (active) setData(response.data) }).catch((err) => { if (active) setError(getErrorMessage(err)) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [instance.region, instance.name, instance.credential_id, hours])
  const points = (data?.points || []).map((p) => ({ time: dayjs(p.timestamp).format('MM-DD HH:mm'), cpu: p.cpu_percent,
    incoming: p.network_in_bytes == null ? undefined : Number((p.network_in_bytes * 8 / (data!.period_seconds * 1e6)).toFixed(3)),
    outgoing: p.network_out_bytes == null ? undefined : Number((p.network_out_bytes * 8 / (data!.period_seconds * 1e6)).toFixed(3)),
    read: p.disk_read_bytes == null ? undefined : Number((p.disk_read_bytes / data!.period_seconds / 1024).toFixed(2)),
    write: p.disk_write_bytes == null ? undefined : Number((p.disk_write_bytes / data!.period_seconds / 1024).toFixed(2)) }))
  const graph = (title: string, unit: string, lines: { key: string; name: string; color: string }[]) => <Card size="small" title={title}>
    {points.some((p) => lines.some((line) => (p as Record<string, unknown>)[line.key] != null)) ? <div style={{ height: 220, minWidth: 0 }}><ResponsiveContainer width="100%" height="100%"><LineChart data={points}>
      <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="time" minTickGap={45} /><YAxis width={65} /><Tooltip formatter={(value) => `${value} ${unit}`} /><Legend />
      {lines.map((line) => <Line key={line.key} type="monotone" dataKey={line.key} name={line.name} stroke={line.color} dot={false} connectNulls={false} />)}
    </LineChart></ResponsiveContainer></div> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该时段暂无可用指标" />}
  </Card>
  return <Card title="资源监控" extra={<Segmented aria-label="性能时间范围" value={hours} onChange={(v) => setHours(Number(v))} options={[{ value: 1, label: '1 小时' }, { value: 6, label: '6 小时' }, { value: 24, label: '24 小时' }]} />}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Typography.Text type="secondary">AWS 实际指标，5 分钟采样；网络及磁盘速率为采样区间平均值。内存历史使用率未采集，不以 0 代替。</Typography.Text>
      {error && <Alert type="error" showIcon message={error} />}
      {!!Object.keys(data?.errors || {}).length && <Alert type="warning" showIcon message={Object.values(data!.errors).join('；')} />}
      <Spin spinning={loading}><Row gutter={[12, 12]}>
        <Col xs={24} lg={8}>{graph('CPU 使用率（%）', '%', [{ key: 'cpu', name: 'CPU', color: '#1677ff' }])}</Col>
        <Col xs={24} lg={8}>{graph('网络速率（Mbps）', 'Mbps', [{ key: 'incoming', name: '入站', color: '#1677ff' }, { key: 'outgoing', name: '出站', color: '#52c41a' }])}</Col>
        <Col xs={24} lg={8}>{graph('磁盘 IO（KB/s）', 'KB/s', [{ key: 'read', name: '读取', color: '#1677ff' }, { key: 'write', name: '写入', color: '#52c41a' }])}</Col>
      </Row></Spin>
    </Space>
  </Card>
}
