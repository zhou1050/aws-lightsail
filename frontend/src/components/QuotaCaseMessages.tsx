import { Alert, Button, Checkbox, Input, List, Modal, Space, Tag, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import api, { getErrorMessage } from '../api/client'
import { copyTerminalLog as copyText } from '../utils/terminalLogs'

const statusLabels: Record<string, string> = { 'pending-amazon': '等待 AWS 回复', 'pending-customer': '等待客户补充', 'work-in-progress': '处理中', unassigned: '待受理', resolved: '已关闭（已解决）', reopened: '已重新打开' }
interface Communication { body: string; submitted_by: string; created_at: string; attachments: string[] }
interface Conversation {
  case: { display_id?: string; subject?: string; status?: string }
  communications: Communication[]
  next_token: string | null
}
export default function QuotaCaseMessages({ credentialId, requestId, region, label, href, closed, onRequestClose, onClose }: {
  credentialId: number; requestId: string; region: string; label: string; href: string; closed: boolean; onRequestClose: () => void; onClose: () => void
}) {
  const [data, setData] = useState<Conversation | null>(null)
  const [draft, setDraft] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [loading, setLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const sequence = useRef(0)
  const reading = useRef(false)
  const writing = useRef(false)
  const isResolved = closed || data?.case.status === 'resolved'
  const url = `/credentials/${credentialId}/quota-requests/${encodeURIComponent(requestId)}/communications`
  const load = async (token?: string) => {
    if (reading.current) return
    reading.current = true
    const request = ++sequence.current
    setLoading(true); setError('')
    try {
      const result = await api.get<Conversation>(url, { params: { region, ...(token ? { next_token: token } : {}) } })
      if (request !== sequence.current) return
      setData((old) => ({ ...result.data, communications: token ? [...(old?.communications || []), ...result.data.communications] : result.data.communications }))
    } catch (reason) {
      if (request === sequence.current) setError(getErrorMessage(reason))
    } finally {
      if (request === sequence.current) { setLoading(false); reading.current = false }
    }
  }
  useEffect(() => { void load(); return () => { sequence.current++ } }, [])
  const send = async () => {
    if (writing.current || !confirmed || !draft.trim() || !data || isResolved) return
    writing.current = true; setSending(true); setError(''); setNotice('')
    try {
      const result = await api.post<{ message: string }>(url, { region, message: draft, confirm_send: true })
      setNotice(result.data.message); setDraft(''); setConfirmed(false)
      void load()
    } catch (reason) {
      setError(getErrorMessage(reason) + ' 草稿已保留；请刷新消息并在 AWS 核对后再决定是否重试。')
      setConfirmed(false)
    } finally { writing.current = false; setSending(false) }
  }
  const copy = async () => {
    try { await copyText(draft); setNotice('内容已复制，可前往 AWS 工单粘贴发送。') }
    catch { setError('无法复制，请选中输入框内容复制后前往 AWS 工单。') }
  }
  const rows = [...(data?.communications || [])].sort((a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0))
  return <Modal title={`工单消息 · ${label} #${credentialId}`} open width={900} maskClosable={false} closable={!sending} keyboard={!sending}
    onCancel={() => { if (!writing.current) onClose() }} footer={<Button disabled={sending} onClick={onClose}>关闭</Button>}>
    <Space wrap size={[6, 4]} style={{ marginBottom: 8 }}>
      <Typography.Text strong>{data?.case.subject || 'AWS 配额支持工单'}</Typography.Text>
      {data?.case.display_id && <Typography.Text copyable>{data.case.display_id}</Typography.Text>}
      {(data?.case.status || closed) && <Tag color={isResolved ? 'default' : 'blue'}>{isResolved ? '已关闭（已解决）' : statusLabels[data!.case.status!] || data!.case.status}</Tag>}
      <Button size="small" loading={loading} disabled={sending} onClick={() => void load()}>刷新消息</Button>
      <Button size="small" danger disabled={sending || isResolved} onClick={onRequestClose}>{isResolved ? '工单已关闭' : '关闭工单'}</Button>
      <Button size="small" href={href} target="_blank" rel="noreferrer">前往 AWS 工单</Button>
    </Space>
    {error && <Alert type="warning" showIcon message={error} style={{ marginBottom: 8 }} />}
    {notice && <Alert type="success" showIcon message={notice} style={{ marginBottom: 8 }} />}
    <div style={{ maxHeight: 'min(42vh, 380px)', overflow: 'auto', marginBottom: 8 }} aria-label="工单往来消息">
      <List size="small" loading={loading && !data} dataSource={rows}
        locale={{ emptyText: data ? '暂无工单消息' : '尚未读取到消息；账户需支持 AWS Support API，并授予读取工单权限。' }}
        renderItem={(row) => <List.Item><div style={{ width: '100%', minWidth: 0 }}>
          <Space wrap size={[8, 0]} style={{ fontSize: 12, color: '#8c8c8c' }}>
            <span style={{ overflowWrap: 'anywhere' }}>{row.submitted_by || 'AWS 未提供发件人'}</span>
            <span>{row.created_at ? new Date(row.created_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '时间未提供'}（北京时间）</span>
          </Space>
          <div style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 240, overflow: 'auto' }}>{row.body}</div>
          {!!row.attachments?.length && <Typography.Text type="secondary" style={{ fontSize: 12 }}>附件：{row.attachments.join('、')}（前往 AWS 工单查看）</Typography.Text>}
        </div></List.Item>} />
    </div>
    {data?.next_token && <Button size="small" loading={loading} disabled={sending} onClick={() => void load(data.next_token!)}>加载更早消息</Button>}
    {isResolved && <Typography.Paragraph type="secondary">工单已解决，当前仅查看消息；重新打开请前往 AWS 支持中心。</Typography.Paragraph>}
    <Input.TextArea aria-label="工单补充说明" value={draft} maxLength={8000} showCount autoSize={{ minRows: 3, maxRows: 8 }} disabled={sending}
      placeholder="填写给 AWS 的补充说明，最多 8000 字符" onChange={(event) => { setDraft(event.target.value); setConfirmed(false); setNotice('') }} />
    <Space wrap size={[8, 4]} style={{ marginTop: 24 }}>
      <Checkbox checked={confirmed} disabled={sending || !data || isResolved} onChange={(event) => setConfirmed(event.target.checked)}>确认发送至当前凭证的工单</Checkbox>
      <Button size="small" type="primary" loading={sending} disabled={!confirmed || !draft.trim() || !data || loading || isResolved} onClick={() => void send()}>发送消息</Button>
      <Button size="small" disabled={!draft.trim() || sending} onClick={() => void copy()}>复制待发送内容</Button>
    </Space>
  </Modal>
}
