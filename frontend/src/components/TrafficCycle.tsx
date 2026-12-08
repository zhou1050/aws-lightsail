import { Tooltip, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { trafficCycle } from '../utils/trafficCycle'
export default function TrafficCycle() {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => { const timer = window.setInterval(() => setNow(new Date()), 60000); return () => window.clearInterval(timer) }, [])
  const cycle = trafficCycle(now)
  const days = Math.floor(cycle.remainingHours / 24), hours = cycle.remainingHours % 24
  return <Tooltip title="平台当月流量和自设门限按 UTC 自然月统计，每月 1 日 00:00 UTC（北京时间 08:00）切换；不是按设备创建日。指标刷新可能延迟，切换月份不自动开机。AWS 套餐额度每月重置，计费仍以 AWS 账单为准。">
    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
      流量统计周期 {cycle.month}（UTC） · 下次重置：<time dateTime={cycle.resetIso}>{cycle.resetBeijing}</time> 北京时间 · 约 {days} 天 {hours} 小时
    </Typography.Text>
  </Tooltip>
}
