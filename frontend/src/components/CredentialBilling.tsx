import { Alert, Button, Descriptions, Modal, Space, Typography } from 'antd'
import { useState } from 'react'
import dayjs from 'dayjs'
import api, { getErrorMessage, type CredentialItem } from '../api/client'

interface CreditBalance {
  currency: string
  remaining: string
  estimated: string | null
  nearest_expiry: string | null
}

interface MonthlyCost {
  month: string
  currency: string
  before_credits: string
  net: string
  estimated: boolean
}

interface BillingSummary {
  queried_at: string
  current_month: string
  previous_month: string
  previous_month_days: number
  balances: CreditBalance[] | null
  costs: MonthlyCost[] | null
  credit_error: string | null
  cost_error: string | null
}

const paymentsUrl = 'https://console.aws.amazon.com/billing/home#/payments'
const creditsUrl = 'https://console.aws.amazon.com/billing/home#/credits'

function money(value: string, currency: string) {
  return new Intl.NumberFormat('zh-CN', { style: 'currency', currency, currencyDisplay: 'code' }).format(Number(value))
}

export default function CredentialBilling({ credential, onClose }: {
  credential: CredentialItem
  onClose: () => void
}) {
  const [loading, setLoading] = useState(false)
  const [summary, setSummary] = useState<BillingSummary | null>(null)
  const [error, setError] = useState('')

  const refresh = async () => {
    setLoading(true)
    setError('')
    try {
      const response = await api.post<BillingSummary>(`/credentials/${credential.id}/billing`)
      setSummary(response.data)
    } catch (reason) {
      setError(getErrorMessage(reason))
    } finally {
      setLoading(false)
    }
  }

  const renderCost = (month: string) => {
    const costs = summary?.costs?.filter((cost) => cost.month === month)
    if (!costs?.length) return summary?.cost_error ? '查询失败' : 'AWS 暂无数据'
    return costs.map((cost) => <div key={cost.currency}>
      抵扣前 {money(cost.before_credits, cost.currency)} · 抵扣后 {money(cost.net, cost.currency)}
      {cost.estimated ? '（AWS 估算）' : ''}
    </div>)
  }

  const balance = summary?.balances?.find((item) => item.currency === 'USD')
  const previousCost = summary?.costs?.find((cost) =>
    cost.month === summary.previous_month && cost.currency === 'USD' && Number(cost.before_credits) > 0)
  const days = balance?.estimated != null && previousCost && summary
    ? Math.floor(Number(balance.estimated) / (Number(previousCost.before_credits) / summary.previous_month_days))
    : null

  return <Modal
    open
    title={`AWS 账单 · ${credential.account_label || '凭证'} #${credential.id}`}
    width={690}
    onCancel={onClose}
    footer={[
      <Button key="close" onClick={onClose}>关闭</Button>,
      <Button key="query" type="primary" loading={loading} onClick={() => void refresh()}>
        {summary ? '刷新账单' : '查询账单'}
      </Button>,
    ]}
  >
    <Space direction="vertical" size={14} style={{ width: '100%' }}>
      <Typography.Text type="secondary">
        手动查询。AWS Cost Explorer 主账单视图每个 API 请求（含分页）收费 0.01 美元；本月数据会延迟更新。
      </Typography.Text>
      {error && <Alert type="error" showIcon message={error} />}
      {summary && <>
        <Descriptions bordered size="small" column={1}>
          <Descriptions.Item label="赠送金余额">
            {summary.credit_error ? '查询失败' : summary.balances?.length ? summary.balances.map((item) =>
              <div key={item.currency}>
                {money(item.remaining, item.currency)}
                {item.estimated != null ? ` · 含未出账抵扣后约 ${money(item.estimated, item.currency)}` : ''}
                {item.nearest_expiry ? ` · 最早于 ${item.nearest_expiry.slice(0, 10)} 到期（UTC）` : ''}
              </div>) : '未查到可用赠送金'}
          </Descriptions.Item>
          <Descriptions.Item label={`本月消费（${summary.current_month}）`}>{renderCost(summary.current_month)}</Descriptions.Item>
          <Descriptions.Item label={`上月消费（${summary.previous_month}）`}>{renderCost(summary.previous_month)}</Descriptions.Item>
          <Descriptions.Item label="查询时间">{dayjs(summary.queried_at).format('YYYY-MM-DD HH:mm:ss')}</Descriptions.Item>
        </Descriptions>
        {summary.credit_error && <Alert showIcon type="warning" message={summary.credit_error} />}
        {summary.cost_error && <Alert showIcon type="warning" message={summary.cost_error} />}
        {summary.balances?.length === 0 && <Alert showIcon type="warning"
          message="当前无可用赠送金，请查看 AWS 付款方式和待付款项。" />}
        {days != null && <Alert showIcon type={days <= 7 ? 'warning' : 'info'}
          message={days === 0 ? '预计赠送金不足以覆盖一天的消费' : `按上月消费速度估算，赠送金约可覆盖 ${days} 天`}
          description="按美元赠送金估算与上月全账户抵扣前日均消费计算。赠送金到期、服务适用范围和用量变化都会影响实际可用时间。" />}
      </>}
      <Space wrap>
        <Typography.Link href={paymentsUrl} target="_blank" rel="noreferrer">现金余额与待付款（AWS）</Typography.Link>
        <Typography.Link href={creditsUrl} target="_blank" rel="noreferrer">赠送金明细（AWS）</Typography.Link>
      </Space>
    </Space>
  </Modal>
}
