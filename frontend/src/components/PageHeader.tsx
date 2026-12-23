import { Card, Space, Typography } from 'antd'
import type { ReactNode } from 'react'

// Shared page chrome: every page uses the same header, spacing and form width.
export const FORM_MAX_WIDTH = 900

type PageHeaderProps = {
  title: ReactNode
  subtitle?: ReactNode
  tags?: ReactNode
  extra?: ReactNode
}

export default function PageHeader({ title, subtitle, tags, extra }: PageHeaderProps) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 8 }}>
      <div style={{ minWidth: 0 }}>
        <Space size={8} wrap align="center">
          <Typography.Title level={3} style={{ margin: 0 }}>{title}</Typography.Title>
          {tags}
        </Space>
        {subtitle ? (
          <Typography.Paragraph type="secondary" style={{ margin: '2px 0 0', fontSize: 12 }}>{subtitle}</Typography.Paragraph>
        ) : null}
      </div>
      {extra ? <Space wrap>{extra}</Space> : null}
    </div>
  )
}

export function PageContainer({ children, maxWidth }: { children: ReactNode; maxWidth?: number }) {
  return (
    <Space direction="vertical" size={8} style={{ width: '100%', maxWidth }}>
      {children}
    </Space>
  )
}

export function FilterBar({ children }: { children: ReactNode }) {
  return (
    <Card size="small">
      <Space wrap>{children}</Space>
    </Card>
  )
}
