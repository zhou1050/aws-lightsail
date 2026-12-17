import QuotaCaseMessages from './QuotaCaseMessages'
import { Alert, Button, Checkbox, Descriptions, InputNumber, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import dayjs from 'dayjs'
import api, { getErrorMessage } from '../api/client'
import { formatRegionOption } from '../utils/regions'

interface Quota { code: string; name: string; value: number | null; adjustable: boolean; unit?: string }
interface RequestRow {
  request_id: string; case_id: string | null; quota_code: string; quota_name: string
  desired_value: number; status: string; created_at?: string; updated_at?: string
}
interface Overview { quotas: Quota[]; requests: RequestRow[]; errors: string[] }
const statuses: Record<string, string> = {
  PENDING: '待审核', CASE_OPENED: '工单已建立', APPROVED: '已批准', DENIED: '已拒绝',
  NOT_APPROVED: '未批准', 'NOT APPROVED': '未批准', CASE_CLOSED: '工单已关闭（请查看处理结果）', INVALID_REQUEST: '申请无效',
}
const pending = (row: RequestRow) => ['PENDING', 'CASE_OPENED', 'UNKNOWN'].includes(row.status)
const caseHref = (row: RequestRow) => row.case_id && /^\d+$/.test(row.case_id)
  ? `https://support.console.aws.amazon.com/support/home#/case/?displayId=${encodeURIComponent(row.case_id)}`
  : 'https://support.console.aws.amazon.com/support/home#/case/history'
const quotaLabel = (code: string, name?: string) => code === 'L-4259AF9B'
  ? 'Instances · 每地区 vCPU 总配额'
  : code === 'L-BBF0F260' ? '静态 IP 数量' : name || code

export default function QuotaRequests({ credentialId, label, initialRegion }: {
  credentialId: number; label?: string; initialRegion?: string
}) {
  const [open, setOpen] = useState(false)
  const [regions, setRegions] = useState<{ name: string; display_name?: string }[]>([])
  const [region, setRegion] = useState(initialRegion || 'ap-northeast-1')
  const [quotaCode, setQuotaCode] = useState('L-4259AF9B')
  const [desired, setDesired] = useState<number | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [data, setData] = useState<Overview>({ quotas: [], requests: [], errors: [] })
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [submitted, setSubmitted] = useState<RequestRow | null>(null)
  const [closedCases, setClosedCases] = useState<Record<string, boolean>>({})
  const [caseTarget, setCaseTarget] = useState<RequestRow | null>(null)
  const [closeTarget, setCloseTarget] = useState<RequestRow | null>(null)
  const [closeError, setCloseError] = useState('')
  const sequence = useRef(0)
  const currentQuota = data.quotas.find((q) => q.code === quotaCode)
  const inProgress = data.requests.find((r) => r.quota_code === quotaCode && pending(r))
  const valid = currentQuota?.adjustable && currentQuota.value != null && desired != null && desired > currentQuota.value

  const load = async () => {
    const request = ++sequence.current
    setLoading(true)
    try {
      const response = await api.get<Overview>(`/credentials/${credentialId}/quota-requests`, { params: { region } })
      if (request !== sequence.current) return
      setData((old) => ({
        ...response.data,
        requests: [
          ...response.data.requests,
          ...old.requests.filter((r) => !response.data.requests.some((item) => item.request_id === r.request_id)),
        ],
      }))
      setError('')
    } catch (reason) {
      if (request === sequence.current) setError(getErrorMessage(reason))
    } finally {
      if (request === sequence.current) setLoading(false)
    }
  }

  useEffect(() => {
    if (!open) { setCaseTarget(null); return }
    setData({ quotas: [], requests: [], errors: [] })
    setSubmitted(null)
    setCloseTarget(null)
    setCaseTarget(null)
    setCloseError('')
    setNotice('')
    setDesired(null)
    setConfirmed(false)
    void load()
    return () => { sequence.current++ }
  }, [open, region, credentialId])

  useEffect(() => {
    if (!open || loading || saving || !data.requests.some(pending)) return
    const timer = window.setTimeout(() => void load(), 15000)
    return () => window.clearTimeout(timer)
  }, [open, loading, saving, data.requests])

  const submit = async () => {
    if (!valid || !confirmed || saving) return
    setSaving(true)
    setError('')
    setConfirmed(false)
    try {
      const response = await api.post<RequestRow & { already_pending: boolean }>(
        `/credentials/${credentialId}/quota-requests`,
        { region, quota_code: quotaCode, desired_value: desired, confirm_submit: true },
      )
      setSubmitted(response.data)
      setData((old) => ({ ...old, requests: [response.data, ...old.requests.filter((r) => r.request_id !== response.data.request_id)] }))
      setNotice(response.data.already_pending ? '已有正在处理的申请，已展示原申请，未重复提交。' : 'AWS 已接收申请。批准后才能使用新增配额。')
    } catch (reason) {
      setError(getErrorMessage(reason) + ' 请先刷新申请记录并在 AWS 核对结果，再决定是否重试。')
    } finally {
      setSaving(false)
    }
  }

  const closeCase = async () => {
    if (!closeTarget?.case_id || saving) return
    setSaving(true)
    setCloseError('')
    sequence.current++
    try {
      const response = await api.post<{ message: string; case_status?: string }>(
        `/credentials/${credentialId}/quota-requests/${encodeURIComponent(closeTarget.request_id)}/close-case`,
        { region, confirm_close: true },
      )
      setNotice(response.data.message)
      setClosedCases((old) => ({ ...old, [`${credentialId}/${region}/${closeTarget.request_id}`]: true }))
      setCloseTarget(null)
      // Do not optimistically mark CASE_CLOSED: AWS owns the quota status.
      await load()
    } catch (reason) {
      setCloseError(getErrorMessage(reason))
    } finally {
      setSaving(false)
    }
  }

  const isClosed = (row: RequestRow) => row.status === 'CASE_CLOSED' || !!closedCases[`${credentialId}/${region}/${row.request_id}`]
  return <>
    {caseTarget && <QuotaCaseMessages key={`${credentialId}/${region}/${caseTarget.request_id}`} credentialId={credentialId}
      requestId={caseTarget.request_id} region={region} label={label || 'AWS 凭证'} href={caseHref(caseTarget)} closed={isClosed(caseTarget)} onRequestClose={() => { setCloseTarget(caseTarget); setCloseError('') }} onClose={() => setCaseTarget(null)} />}
    <Button size="small" onClick={() => {
      setRegion(initialRegion || 'ap-northeast-1')
      setOpen(true)
      setError('')
      void api.get<{ name: string; display_name?: string }[]>('/catalog/regions', { params: { credential_id: credentialId } })
        .then((response) => setRegions(response.data))
        .catch(() => setRegions([]))
    }}>配额申请 / 工单</Button>
    <Modal title={`Lightsail 配额申请 / 工单 · ${label || 'AWS 凭证'} #${credentialId}`}
      open={open} width={1000} maskClosable={false} closable={!saving} keyboard={!saving}
      onCancel={() => { if (!saving) setOpen(false) }}
      footer={<Button disabled={saving} onClick={() => setOpen(false)}>关闭</Button>}
    >
      <Space direction="vertical" size={16} style={{ width: '100%' }}>
        <Alert type="info" showIcon message="配额不足可向 AWS 申请提升"
          description="填写新的总配额（不是增加量）。Instances 配额单位为 vCPU，不是服务器台数。申请受理不代表已批准，处理中每 15 秒刷新。AWS 可能稍后建立工单；自动处理的申请可能没有工单号。" />
        <Space wrap>
          <Typography.Text>申请地区</Typography.Text>
          <Select aria-label="申请地区" value={region} disabled={saving} style={{ width: 320, maxWidth: 'calc(100vw - 80px)' }}
            onChange={setRegion} showSearch optionFilterProp="label"
            options={(regions.some((r) => r.name === region) ? regions : [{ name: region }, ...regions])
              .map((r) => ({ value: r.name, label: formatRegionOption(r.name, r.display_name) }))} />
          <Button loading={loading} disabled={saving} onClick={() => void load()}>刷新申请记录</Button>
        </Space>
        {error && <Alert type="error" showIcon message={error} />}
        {data.errors.map((item) => <Alert key={item} type="warning" showIcon message={item} />)}
        {notice && <Alert type="success" showIcon message={notice} />}
        {submitted && <Descriptions bordered size="small" column={1} items={[
          { key: 'id', label: '申请编号', children: <Typography.Text copyable>{submitted.request_id}</Typography.Text> },
          { key: 'case', label: '工单标识（AWS CaseId）', children: (data.requests.find((r) => r.request_id === submitted.request_id) || submitted).case_id || 'AWS 尚未返回工单号，请刷新记录' },
        ]} />}
        <Space wrap align="start">
          <Space direction="vertical">
            <Typography.Text>配额项目</Typography.Text>
            <Select aria-label="配额项目" value={quotaCode} style={{ width: 320, maxWidth: 'calc(100vw - 80px)' }} disabled={loading || saving}
              onChange={(value) => { setQuotaCode(value); setDesired(null); setConfirmed(false) }}
              options={data.quotas.map((q) => ({ value: q.code, label: quotaLabel(q.code, q.name) }))} />
          </Space>
          <Space direction="vertical">
            <Typography.Text>当前配额：{currentQuota?.value ?? '未能读取'}</Typography.Text>
            <InputNumber aria-label="新的总配额" placeholder="新的总配额" value={desired} min={0} max={10000000000}
              disabled={loading || saving || !currentQuota?.adjustable} onChange={(value) => { setDesired(value); setConfirmed(false) }} />
          </Space>
        </Space>
        {inProgress && <Alert type="warning" showIcon message={`该项目已有正在处理的申请：${inProgress.request_id}`}
          description={<Space wrap style={{ marginTop: 8 }}>
            {inProgress.case_id && <Button size="small" onClick={() => setCaseTarget(inProgress)}>工单消息 / 回复</Button>}
            <Button size="small" href={caseHref(inProgress)} target="_blank" rel="noreferrer">查看 / 跟进工单</Button>
            <Button size="small" disabled={saving || loading || isClosed(inProgress)} onClick={() => { setCloseTarget(inProgress); setCloseError('') }}>
              {inProgress.case_id ? isClosed(inProgress) ? '工单已关闭' : '关闭工单' : '查看撤回指引'}
            </Button>
          </Space>} />}
        {(!currentQuota || !currentQuota.adjustable) && !loading && <Typography.Text type="warning">
          当前项目无法通过接口申请，请使用下方 AWS 支持中心入口。
        </Typography.Text>}
        <Checkbox checked={confirmed} disabled={saving} onChange={(event) => setConfirmed(event.target.checked)}>
          我确认向当前凭证对应的 AWS 账户提交该地区配额提升申请，并允许 AWS 建立支持工单
        </Checkbox>
        <Button type="primary" loading={saving} disabled={!confirmed || !valid || !!inProgress || loading} onClick={() => void submit()}>
          提交配额申请
        </Button>
        <Table<RequestRow> size="small" rowKey="request_id" dataSource={data.requests} loading={loading}
          pagination={{ pageSize: 10, hideOnSinglePage: true }} scroll={{ x: 1150 }}
          columns={[
            { title: '配额项目', render: (_, row) => quotaLabel(row.quota_code, row.quota_name) },
            { title: '申请总额', dataIndex: 'desired_value' },
            { title: '状态', render: (_, row) => <Tag color={row.status === 'APPROVED' ? 'success' : pending(row) ? 'processing' : 'default'}>{statuses[row.status] || row.status}</Tag> },
            { title: '申请编号', dataIndex: 'request_id', render: (value: string) => <Typography.Text copyable>{value}</Typography.Text> },
            { title: '工单标识（AWS CaseId）', dataIndex: 'case_id', render: (value: string | null) => value ? <Typography.Text copyable>{value}</Typography.Text> : 'AWS 尚未返回' },
            { title: '提交时间', dataIndex: 'created_at', render: (value?: string) => value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '-' },
            { title: '操作', fixed: 'right', width: 180, render: (_, row) => <Space direction="vertical" size={4}>
              {row.case_id && <Button size="small" onClick={() => setCaseTarget(row)}>工单消息 / 回复</Button>}
              <Button size="small" href={caseHref(row)} target="_blank" rel="noreferrer">{row.case_id ? '查看 / 跟进工单' : '前往 AWS 支持中心'}</Button>
              {(row.case_id || pending(row)) && <Button size="small" danger={!!row.case_id} disabled={saving || loading || isClosed(row)}
                onClick={() => { setCloseTarget(row); setCloseError('') }}>
                {row.case_id ? isClosed(row) ? '工单已关闭' : '关闭工单' : '查看撤回指引'}
              </Button>}
            </Space> },
          ]} />
        <Space wrap>
          <Typography.Link href={`https://console.aws.amazon.com/servicequotas/home?region=${encodeURIComponent(region)}#!/services/lightsail/quotas`} target="_blank" rel="noreferrer">AWS 配额与申请记录</Typography.Link>
          <Typography.Link href="https://support.console.aws.amazon.com/support/home#/case/create" target="_blank" rel="noreferrer">AWS 支持中心：创建其他工单</Typography.Link>
          <Typography.Link href="https://support.console.aws.amazon.com/support/home#/case/history" target="_blank" rel="noreferrer">AWS 工单记录</Typography.Link>
        </Space>
        <Typography.Text type="secondary">关闭支持工单不等于撤回配额申请；旧申请结束且 AWS 状态同步后，才能重新提交同一项目。AWS Support API 受支持计划和权限限制。打开 AWS 页面后，请确认登录的是当前凭证对应的账户。</Typography.Text>
      </Space>
    </Modal>
    <Modal title={closeTarget?.case_id ? '关闭工单（标记为已解决）' : '撤回申请指引'}
      open={!!closeTarget} width={640} maskClosable={false} closable={!saving} keyboard={!saving}
      onCancel={() => { if (!saving) setCloseTarget(null) }}
      footer={<Space wrap>
        <Button disabled={saving} onClick={() => setCloseTarget(null)}>返回</Button>
        <Button type="primary" href={closeTarget ? caseHref(closeTarget) : undefined} target="_blank" rel="noreferrer">前往 AWS 工单</Button>
        {closeTarget?.case_id && <Button danger loading={saving} onClick={() => void closeCase()}>确认关闭工单</Button>}
      </Space>}>
      {closeTarget && <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <Alert type="warning" showIcon message="关闭工单即标记为“已解决”，AWS 将停止跟进当前工单"
          description="确认后调用 AWS ResolveCase。配额申请状态单独展示，不会被改成已批准；也不会自动提交新申请。" />
        <Typography.Text>账户：{label || 'AWS 凭证'} #{credentialId} · 地区：{region}</Typography.Text>
        <Typography.Text>申请总额：{closeTarget.desired_value} · 申请编号：{closeTarget.request_id}</Typography.Text>
        <Typography.Text>工单标识：{closeTarget.case_id || 'AWS 尚未建立工单，当前没有可关闭的工单。'}</Typography.Text>
        <Typography.Text type="secondary">API 关闭需要当前账户具备 AWS Support API 支持计划及工单查询、关闭权限；不满足时，请使用“前往 AWS 工单”在控制台处理。</Typography.Text>
        {closeError && <Alert type="error" showIcon message={closeError} />}
      </Space>}
    </Modal>
  </>
}
