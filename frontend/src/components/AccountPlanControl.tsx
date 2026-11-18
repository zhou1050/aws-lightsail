import { Alert, Button, Checkbox, Descriptions, Modal, Space, Tag, Typography, message } from 'antd'
import { useState } from 'react'
import api, { getErrorMessage, type CredentialItem } from '../api/client'
import { useAuth } from '../auth/AuthContext'

interface AccountPlan {
  plan_type: string
  status: string
  remaining?: string | null
  currency?: string | null
  expires_at?: string | null
}

export default function AccountPlanControl({ credential }: { credential: CredentialItem }) {
  const { user } = useAuth()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [plan, setPlan] = useState<AccountPlan | null>(null)
  const [error, setError] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [needsRefresh, setNeedsRefresh] = useState(false)

  const load = async () => {
    setLoading(true)
    setError('')
    setConfirmed(false)
    try {
      const response = await api.get<{ plan: AccountPlan | null }>(`/credentials/${credential.id}/plan`)
      setPlan(response.data.plan)
      setNeedsRefresh(false)
    } catch (reason) {
      setPlan(null)
      setError(getErrorMessage(reason))
    } finally {
      setLoading(false)
    }
  }

  const upgrade = async () => {
    if (!confirmed || plan?.plan_type !== 'FREE' || busy || loading || needsRefresh) return
    setBusy(true)
    setError('')
    try {
      const response = await api.post<AccountPlan & { message: string }>(
        `/credentials/${credential.id}/plan/upgrade`,
        { confirm_paid: true },
        { timeout: 90000 },
      )
      setPlan({ plan_type: response.data.plan_type, status: response.data.status })
      setConfirmed(false)
      message.success(response.data.message)
    } catch (reason) {
      setError(getErrorMessage(reason))
      setConfirmed(false)
      setNeedsRefresh(true)
    } finally {
      setBusy(false)
    }
  }

  if (!user?.is_admin) return null

  return <>
    <Button size="small" onClick={() => {
      setOpen(true)
      setPlan(null)
      void load()
    }}>激活账户</Button>
    <Modal
      open={open}
      title={`激活账户 · ${credential.account_label || '凭证'} #${credential.id}`}
      width={650}
      onCancel={() => { if (!busy) setOpen(false) }}
      closable={!busy}
      maskClosable={false}
      keyboard={!busy}
      footer={[
        <Button key="close" disabled={busy} onClick={() => setOpen(false)}>关闭</Button>,
        <Button key="refresh" loading={loading} disabled={busy} onClick={() => void load()}>刷新计划状态</Button>,
        ...(plan?.plan_type === 'FREE' ? [
          <Button key="upgrade" type="primary" danger loading={busy}
            disabled={!confirmed || loading || needsRefresh} onClick={() => void upgrade()}>
            确认升级为付费计划
          </Button>,
        ] : []),
      ]}
    >
      <Space direction="vertical" size={16} style={{ width: '100%' }}>
        <Typography.Text>将当前 AWS 账户从免费计划升级为付费计划。</Typography.Text>
        <Descriptions bordered size="small" column={1}>
          <Descriptions.Item label="当前计划">
            {loading ? '查询中' : plan
              ? <Tag color={plan.plan_type === 'PAID' ? 'blue' : 'green'}>{plan.plan_type === 'PAID' ? '付费计划' : '免费计划'}</Tag>
              : 'AWS 未提供计划状态'}
          </Descriptions.Item>
          {plan?.remaining != null && plan.currency && <Descriptions.Item label="Free Tier 余额">
            {new Intl.NumberFormat('zh-CN', { style: 'currency', currency: plan.currency, currencyDisplay: 'code' }).format(Number(plan.remaining))}
          </Descriptions.Item>}
        </Descriptions>
        {!loading && !error && !plan && <Alert showIcon type="info"
          message="该账户没有可读取的 Free Tier 计划记录，请在 AWS 控制台确认当前计划。" />}
        {plan?.plan_type === 'PAID' && <Alert showIcon type="success" message="当前已是付费计划" />}
        {plan?.plan_type === 'FREE' && <>
          <Alert showIcon type="warning"
            message="升级后，超出抵扣额度或不适用抵扣的费用将按 AWS 标准计费。付费计划无法退回免费计划。"
            description="剩余有效抵扣额度按 AWS 规则继续使用。" />
          <Checkbox disabled={busy || loading || needsRefresh} checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)}>
            我确认升级此 AWS 账户，并接受按量计费。
          </Checkbox>
        </>}
        {error && <Alert showIcon type="error" message={error} />}
        <Space wrap>
          <Typography.Link href="https://console.aws.amazon.com/billing/home#/" target="_blank" rel="noreferrer">在 AWS 查看账户计划</Typography.Link>
          <Typography.Link href="https://aws.amazon.com/free/free-tier-faqs/" target="_blank" rel="noreferrer">AWS Free Tier 计划说明</Typography.Link>
        </Space>
      </Space>
    </Modal>
  </>
}
