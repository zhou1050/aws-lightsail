import { Alert, Button, Card, Checkbox, Descriptions, Form, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import dayjs from 'dayjs'
import api, { getErrorMessage, type CredentialItem, type CredentialOut } from '../api/client'
import PageHeader, { FilterBar, PageContainer } from '../components/PageHeader'

interface OrganizationAccount {
  id: string
  name: string
  email: string | null
  state: string
  joined_at: string | null
}
interface AccountRequest {
  request_id: string
  account_name: string | null
  state: string
  account_id: string | null
  requested_at: string | null
  completed_at: string | null
  failure_reason: string | null
}
interface OrganizationOverview {
  account_id: string
  organization: { id: string; management_account_id: string; feature_set: string } | null
  is_management_account: boolean
  accounts: OrganizationAccount[]
  requests: AccountRequest[]
  errors: string[]
}

const requestStates: Record<string, { label: string; color: string }> = {
  IN_PROGRESS: { label: '创建中', color: 'processing' },
  SUCCEEDED: { label: '创建成功', color: 'success' },
  FAILED: { label: '创建失败', color: 'error' },
  UNKNOWN: { label: '状态待确认', color: 'warning' },
}
const failures: Record<string, string> = {
  ACCOUNT_LIMIT_EXCEEDED: '组织账户数量已达上限',
  EMAIL_ALREADY_EXISTS: '邮箱已被 AWS 账户使用',
  INVALID_EMAIL: '邮箱不符合 AWS 规则',
  MISSING_PAYMENT_INSTRUMENT: '管理账户缺少付款方式',
  INVALID_PAYMENT_INSTRUMENT: '管理账户付款方式不可用',
  CONCURRENT_ACCOUNT_MODIFICATION: '账户有其他操作正在进行',
  INTERNAL_FAILURE: 'AWS 内部处理失败',
}

export default function OrganizationPage() {
  const [search] = useSearchParams()
  const [credentials, setCredentials] = useState<CredentialItem[]>([])
  const [credentialId, setCredentialId] = useState<number>()
  const [loading, setLoading] = useState(false)
  const [creating, setCreating] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [data, setData] = useState<OrganizationOverview | null>(null)
  const [form] = Form.useForm()
  const confirmed = Form.useWatch('confirm_billing', form)
  const sequence = useRef(0)

  useEffect(() => {
    void api.get<CredentialOut>('/credentials').then(({ data }) => {
      setCredentials(data.items)
      const requested = Number(search.get('credential_id'))
      setCredentialId(data.items.find((item) => item.id === requested)?.id ||
        data.items.find((item) => item.is_default)?.id || data.items[0]?.id)
    }).catch((reason) => setError(getErrorMessage(reason)))
  }, [])

  const load = async (id: number) => {
    const request = ++sequence.current
    setLoading(true)
    setError('')
    try {
      const response = await api.get<OrganizationOverview>('/organization', { params: { credential_id: id } })
      if (request !== sequence.current) return
      setData((previous) => {
        const requests = new Map(response.data.requests.map((item) => [item.request_id, item]))
        if (response.data.is_management_account) {
          previous?.requests.forEach((item) => {
            if (['IN_PROGRESS', 'UNKNOWN'].includes(item.state) && !requests.has(item.request_id)) requests.set(item.request_id, item)
          })
        }
        return { ...response.data, requests: [...requests.values()] }
      })
    } catch (reason) {
      if (request === sequence.current) setError(getErrorMessage(reason))
    } finally {
      if (request === sequence.current) setLoading(false)
    }
  }

  useEffect(() => {
    sequence.current++
    setData(null)
    if (credentialId) void load(credentialId)
    return () => { sequence.current++ }
  }, [credentialId])

  useEffect(() => {
    if (!credentialId || loading || creating || !data?.requests.some((item) => ['IN_PROGRESS', 'UNKNOWN'].includes(item.state))) return
    const timer = window.setTimeout(() => void load(credentialId), 10000)
    return () => window.clearTimeout(timer)
  }, [credentialId, loading, creating, data])

  const submit = async () => {
    if (!credentialId || !data?.is_management_account) return
    const values = await form.validateFields().catch(() => null)
    if (!values) return
    setCreating(true)
    setError('')
    try {
      const response = await api.post<AccountRequest>('/organization/accounts', values, {
        params: { credential_id: credentialId }, timeout: 90000,
      })
      setData((current) => current ? {
        ...current, requests: [response.data, ...current.requests.filter((item) => item.request_id !== response.data.request_id)],
      } : current)
      setOpen(false)
      form.resetFields()
    } catch (reason) {
      setError(getErrorMessage(reason))
      form.setFieldValue('confirm_billing', false)
    } finally {
      setCreating(false)
    }
  }

  const close = () => { if (!creating) { setOpen(false); form.resetFields() } }

  return <PageContainer>
    <PageHeader title="AWS 组织子账户" subtitle="使用组织管理账户创建子账户，并查看 AWS 返回的创建进度。" />
    <FilterBar>
      <Select aria-label="组织管理凭证" style={{ minWidth: 240 }} value={credentialId}
        placeholder="选择组织管理账户凭证" disabled={creating || open}
        onChange={setCredentialId}
        options={credentials.map((item) => ({ value: item.id, label: `${item.account_label || '凭证'} #${item.id}` }))}
      />
      <Button loading={loading} disabled={!credentialId || creating} onClick={() => credentialId && void load(credentialId)}>刷新组织信息</Button>
      <Button type="primary" disabled={loading || !data?.is_management_account} onClick={() => { setError(''); setOpen(true) }}>创建子账户</Button>
    </FilterBar>
    {error && !open && <Alert type="error" showIcon message={error} style={{ marginBottom: 16 }} />}
    {data && <>
      <Card style={{ marginBottom: 16 }}>
        <Descriptions size="small" column={1}>
          <Descriptions.Item label="当前 AWS 账户">{data.account_id}</Descriptions.Item>
          <Descriptions.Item label="组织">{data.organization?.id || '未加入组织'}</Descriptions.Item>
          {data.organization && <Descriptions.Item label="管理账户">{data.organization.management_account_id}</Descriptions.Item>}
        </Descriptions>
        {!data.organization ? <Alert type="warning" showIcon
          message="当前账户未加入 AWS 组织。创建子账户需要现有组织的管理账户凭证。"
          description="创建或加入 Organizations 会影响 Free Tier 赠送额度。请先在 AWS 控制台确认组织与计费安排。" />
          : !data.is_management_account ? <Alert type="info" showIcon message="当前凭证属于组织成员账户，请绑定组织管理账户凭证后创建子账户。" /> : null}
        {data.errors.map((item) => <Alert key={item} type="warning" showIcon message={item} style={{ marginTop: 12 }} />)}
      </Card>
      {data.is_management_account && <>
        <Card title="子账户创建记录" style={{ marginBottom: 16 }}>
          <Typography.Paragraph type="secondary">创建中每 10 秒刷新。AWS 在后台创建账户，请以创建状态为准。</Typography.Paragraph>
          <Table<AccountRequest> rowKey="request_id" dataSource={data.requests}
            pagination={{ pageSize: 10 }} scroll={{ x: 'max-content' }}
            columns={[
              { title: '账户名称', dataIndex: 'account_name' },
              { title: '状态', dataIndex: 'state', render: (value: string) => {
                const status = requestStates[value] || requestStates.UNKNOWN
                return <Tag color={status.color}>{status.label}</Tag>
              } },
              { title: '账户 ID', dataIndex: 'account_id' },
              { title: '请求 ID', dataIndex: 'request_id' },
              { title: '提交时间', dataIndex: 'requested_at', render: (value: string | null) => value ? dayjs(value).format('YYYY-MM-DD HH:mm:ss') : '-' },
              { title: '失败原因', dataIndex: 'failure_reason', render: (value: string | null) => value ? `${failures[value] || 'AWS 返回失败'}（${value}）` : '-' },
            ]}
          />
        </Card>
        <Card title="组织账户列表">
          <Table<OrganizationAccount> rowKey="id" dataSource={data.accounts}
            pagination={{ pageSize: 20 }} scroll={{ x: 'max-content' }}
            columns={[
              { title: '账户名称', dataIndex: 'name' },
              { title: '账户 ID', dataIndex: 'id' },
              { title: '邮箱', dataIndex: 'email' },
              { title: '状态', dataIndex: 'state' },
            ]}
          />
        </Card>
      </>}
    </>}
    <Typography.Paragraph style={{ marginTop: 16 }}>
      <Typography.Link href="https://console.aws.amazon.com/organizations/v2/home/accounts" target="_blank" rel="noreferrer">AWS 组织控制台</Typography.Link>
      {' · '}
      <Typography.Link href="https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-FAQ.html" target="_blank" rel="noreferrer">Organizations 与免费额度说明</Typography.Link>
    </Typography.Paragraph>
    <Modal open={open} title="创建 AWS 组织子账户" width={650}
      okText="确认提交创建" cancelText="取消" confirmLoading={creating}
      okButtonProps={{ disabled: !confirmed }}
      cancelButtonProps={{ disabled: creating }}
      onOk={() => void submit()} onCancel={close}
      closable={!creating} maskClosable={false} keyboard={!creating} destroyOnClose>
      <Alert type="warning" showIcon style={{ marginBottom: 16 }}
        message="新账户的费用由组织管理账户统一结算。"
        description="AWS 会创建默认管理角色 OrganizationAccountAccessRole。创建成功后，如需通过 NodeKeeper 管理该子账户资源，请再绑定该子账户的访问凭证。" />
      <Form form={form} layout="vertical" disabled={creating} preserve={false} initialValues={{ confirm_billing: false }}>
        <Form.Item name="account_name" label="账户名称" rules={[
          { required: true, message: '请输入账户名称' },
          { max: 50, pattern: /^[\x20-\x7e]+$/, message: '使用英文、数字、空格或英文符号，最多 50 个字符' },
        ]}><Input maxLength={50} autoComplete="off" /></Form.Item>
        <Form.Item name="email" label="账户邮箱" extra="必须是尚未用于其他 AWS 账户的有效邮箱，最多 64 个 ASCII 字符。"
          rules={[{ required: true, type: 'email', max: 64, message: '请输入有效邮箱，最多 64 个字符' }]}>
          <Input autoComplete="off" />
        </Form.Item>
        <Form.Item name="confirm_billing" valuePropName="checked"
          rules={[{ validator: async (_, value) => { if (!value) throw new Error('请确认统一结算费用') } }]}>
          <Checkbox>我确认创建此子账户，并由组织管理账户统一结算其费用。</Checkbox>
        </Form.Item>
      </Form>
      {error && <Alert type="error" showIcon message={error} />}
    </Modal>
  </PageContainer>
}
