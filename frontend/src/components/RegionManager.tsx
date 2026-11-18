import { Alert, Button, Modal, Popconfirm, Space, Table, Tag, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import api, { getErrorMessage } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegionOption } from '../utils/regions'

interface RegionStatus {
  name: string
  display_name: string
  status: string
}

const statuses: Record<string, { label: string; color: string }> = {
  ENABLED: { label: '已启用', color: 'success' },
  ENABLED_BY_DEFAULT: { label: '默认启用', color: 'success' },
  ENABLING: { label: '启用中', color: 'processing' },
  DISABLED: { label: '未启用', color: 'default' },
  DISABLING: { label: '停用中', color: 'warning' },
  UNKNOWN: { label: '状态未知', color: 'warning' },
}

export default function RegionManager({ credentialId, label, onCloseReady }: {
  credentialId: number
  label?: string
  onCloseReady?: (regions: string[]) => void
}) {
  const { user } = useAuth()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<RegionStatus[]>([])
  const [enabling, setEnabling] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const sequence = useRef(0)

  const load = async () => {
    const request = ++sequence.current
    setLoading(true)
    setError('')
    try {
      const response = await api.get<RegionStatus[]>(`/credentials/${credentialId}/regions`)
      if (request === sequence.current) setItems(response.data)
    } catch (reason) {
      if (request === sequence.current) setError(getErrorMessage(reason))
    } finally {
      if (request === sequence.current) setLoading(false)
    }
  }

  useEffect(() => {
    if (!open || loading || enabling || !items.some((item) => ['ENABLING', 'DISABLING'].includes(item.status))) return
    const timer = window.setTimeout(() => void load(), 10000)
    return () => window.clearTimeout(timer)
  }, [open, loading, items, enabling])

  const enable = async (region: string) => {
    setEnabling(region)
    setError('')
    try {
      const response = await api.post<{ status: string; message: string }>(
        `/credentials/${credentialId}/regions/${region}/enable`,
      )
      setNotice(response.data.message)
      setItems((current) => current.map((item) => item.name === region ? { ...item, status: response.data.status } : item))
    } catch (reason) {
      setError(getErrorMessage(reason))
    } finally {
      setEnabling(null)
    }
  }

  const close = () => {
    if (enabling) return
    sequence.current++
    setOpen(false)
    setLoading(false)
    onCloseReady?.(items.filter((item) => ['ENABLED', 'ENABLED_BY_DEFAULT'].includes(item.status)).map((item) => item.name))
  }

  return <>
    <Button size="small" onClick={() => {
      setItems([])
      setNotice('')
      setOpen(true)
      void load()
    }}>区域管理</Button>
    <Modal
      title={`区域管理 · ${label || 'AWS 凭证'} #${credentialId}`}
      open={open}
      width={760}
      onCancel={close}
      closable={!enabling}
      maskClosable={false}
      keyboard={!enabling}
      footer={[
        <Button key="refresh" loading={loading} disabled={!!enabling} onClick={() => void load()}>刷新状态</Button>,
        <Button key="close" type="primary" disabled={!!enabling} onClick={close}>完成</Button>,
      ]}
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Typography.Text>显示 Lightsail 支持的区域。启用作用于当前 AWS 账户，完成后可在该区域创建资源。启用过程中每 10 秒刷新状态。</Typography.Text>
        {notice && <Alert type="info" showIcon message={notice} />}
        {error && <Alert type="error" showIcon message={error} />}
        <Table<RegionStatus>
          size="small"
          rowKey="name"
          dataSource={items}
          loading={loading}
          pagination={false}
          scroll={{ y: 390 }}
          columns={[
            { title: '区域', render: (_, row) => formatRegionOption(row.name, row.display_name) },
            { title: '状态', dataIndex: 'status', render: (value: string) => {
              const status = statuses[value] || statuses.UNKNOWN
              return <Tag color={status.color}>{status.label}</Tag>
            } },
            { title: '操作', render: (_, row) => user?.is_admin && row.status === 'DISABLED' ? (
              <Popconfirm
                title={`确认启用 ${formatRegionOption(row.name, row.display_name)}？`}
                description="AWS 会异步处理，请等待状态变成已启用后再开通实例。"
                okText="确认启用"
                cancelText="取消"
                onConfirm={() => enable(row.name)}
              >
                <Button size="small" type="primary" loading={enabling === row.name} disabled={loading || !!enabling}>启用区域</Button>
              </Popconfirm>
            ) : null },
          ]}
        />
        <Typography.Link href="https://console.aws.amazon.com/billing/home#/account" target="_blank" rel="noreferrer">
          在 AWS 账户页查看区域设置
        </Typography.Link>
      </Space>
    </Modal>
  </>
}
