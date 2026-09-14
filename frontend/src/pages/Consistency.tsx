import { Alert, Button, Input, Modal, Space, Table, Typography, message } from 'antd'
import { useEffect, useState } from 'react'
import dayjs from 'dayjs'
import api, { ConsistencyIssue, ConsistencyIssueList, getErrorMessage } from '../api/client'
import StatusDot from '../components/StatusDot'
import { consistencyStatusMeta } from '../utils/status'

const issueTypeLabels: Record<string, string> = {
  panel_host_mismatch: '面板节点地址不一致',
  panel_port_mismatch: '面板节点端口不一致',
  dns_target_mismatch: 'DNS 记录目标不一致',
  panel_node_missing: '面板节点已不存在',
  orphan_panel_node: '面板孤儿节点',
  sni_server_name_mismatch: 'SNI 与面板配置不一致',
}

export default function ConsistencyPage() {
  const [result, setResult] = useState<ConsistencyIssueList>({
    items: [],
    total: 0,
    unresolved_count: 0,
    orphan_exclude_tags: [],
  })
  const [loading, setLoading] = useState(false)
  const [marking, setMarking] = useState<ConsistencyIssue | null>(null)
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const response = await api.get<ConsistencyIssueList>('/consistency')
      setResult(response.data)
    } catch (err) {
      message.error(getErrorMessage(err, '读取一致性巡检结果失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const openMark = (issue: ConsistencyIssue) => {
    setMarking(issue)
    setNote(issue.expected_note || '')
  }

  const saveExpected = async () => {
    if (!marking || !note.trim()) {
      message.warning('请填写为什么该项符合预期')
      return
    }
    setSaving(true)
    try {
      await api.post(`/consistency/${marking.id}/expected`, { note: note.trim() })
      message.success('已标记为符合预期；实际值变化时会重新提醒')
      setMarking(null)
      setNote('')
      await load()
    } catch (err) {
      message.error(getErrorMessage(err, '标记失败'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Typography.Title level={2} style={{ margin: 0 }}>配置一致性</Typography.Title>
        <Button onClick={() => void load()} loading={loading}>刷新结果</Button>
      </div>
      <Alert
        showIcon
        type="info"
        message={`当前 ${result.unresolved_count} 条待处理，${result.total} 条已记录`}
        description={
          <Space direction="vertical" size={2}>
            <span>巡检每小时运行一次，只报告配置漂移，绝不会自动修改面板、DNS、实例或本地绑定。</span>
            <span>
              {result.orphan_exclude_tags.length > 0
                ? `带有 ${result.orphan_exclude_tags.join('、')} 标签的面板节点不参与孤儿检查。`
                : '当前未配置孤儿排除标签，所有非模板面板节点都参与孤儿检查。'}
            </span>
          </Space>
        }
      />
      <Table<ConsistencyIssue>
        rowKey="id"
        loading={loading}
        dataSource={result.items}
        pagination={{ pageSize: 30 }}
        columns={[
          {
            title: '状态',
            width: 120,
            render: (_, row) => {
              const meta = consistencyStatusMeta[row.is_expected ? 'expected' : 'unresolved']
              return <StatusDot color={meta.color} label={meta.label} />
            },
          },
          {
            title: '类型',
            dataIndex: 'issue_type',
            width: 190,
            render: (value: string) => issueTypeLabels[value] || value,
          },
          { title: '对象', dataIndex: 'object_label', width: 260 },
          {
            title: '期望值 / 实际值',
            render: (_, row) => (
              <Space direction="vertical" size={2}>
                <Typography.Text><Typography.Text type="secondary">期望：</Typography.Text>{row.expected_value}</Typography.Text>
                <Typography.Text><Typography.Text type="secondary">实际：</Typography.Text>{row.actual_value}</Typography.Text>
              </Space>
            ),
          },
          {
            title: '首次发现',
            width: 180,
            render: (_, row) => dayjs(row.first_detected_at).format('YYYY-MM-DD HH:mm:ss'),
          },
          {
            title: '操作',
            width: 170,
            render: (_, row) => (
              <Space direction="vertical" size={2}>
                <Button type="link" size="small" onClick={() => openMark(row)}>
                  {row.is_expected ? '修改符合预期备注' : '标记为符合预期'}
                </Button>
                {row.expected_note && (
                  <Typography.Text type="secondary" style={{ maxWidth: 180 }}>
                    {row.expected_note}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
        ]}
      />
      <Modal
        title="标记为符合预期"
        open={marking !== null}
        okText="确认标记"
        cancelText="取消"
        confirmLoading={saving}
        onOk={() => void saveExpected()}
        onCancel={() => {
          setMarking(null)
          setNote('')
        }}
      >
        <Typography.Paragraph type="secondary">
          标记后该项不再告警；如果巡检发现实际值再次变化，会自动恢复为待处理并重新提醒。
        </Typography.Paragraph>
        <Input.TextArea
          rows={4}
          maxLength={512}
          showCount
          value={note}
          placeholder="请说明该不一致为什么符合预期"
          onChange={(event) => setNote(event.target.value)}
        />
      </Modal>
    </Space>
  )
}
