import { Tag, Tooltip } from 'antd'

interface Address {
  public_ip?: string | null
  last_known_public_ip?: string | null
  last_known_ip_seen_at?: string | null
}

export default function InstanceIp({ instance }: { instance?: Address }) {
  const current = instance?.public_ip
  const previous = !current && instance?.last_known_public_ip
  return <Tooltip title={previous ? `上次已知 IP，仅供记录，当前不代表仍归该实例使用或可连接。${instance?.last_known_ip_seen_at ? '记录时间：' + new Date(instance.last_known_ip_seen_at).toLocaleString() : ''}` : undefined}>
    <span style={{ whiteSpace: 'nowrap' }}>
      {current || previous || '—'}
      {previous && <Tag style={{ marginInlineStart: 6, marginInlineEnd: 0 }}>上次 IP</Tag>}
    </span>
  </Tooltip>
}
