import {
  Alert,
  Button,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  message,
  Modal,
  Card,
  Select,
  Switch,
  Radio,
} from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import api, { CredentialItem, CredentialOut, Instance, getErrorMessage } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegion } from '../utils/regions'
import { monitorStatusMeta } from '../utils/status'
import StatusDot from '../components/StatusDot'

const stateColor: Record<string, string> = {
  running: 'green',
  stopped: 'default',
  pending: 'processing',
  stopping: 'orange',
  starting: 'processing',
}

interface PanelNode {
  id: number
  type: string
  name?: string | null
  host?: string | null
  available_status?: number | null
  traffic_bytes?: number
  enabled?: boolean
}

export default function InstancesPage() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [data, setData] = useState<Instance[]>([])
  const [creds, setCreds] = useState<CredentialItem[]>([])
  const [filterCred, setFilterCred] = useState<number | 'all'>('all')
  const [loading, setLoading] = useState(false)
  const [acting, setActing] = useState<string | null>(null)
  const [limitModal, setLimitModal] = useState<Instance | null>(null)
  const [deleteModal, setDeleteModal] = useState<Instance | null>(null)
  const [replaceModal, setReplaceModal] = useState<Instance | null>(null)
  const [deletePanelAction, setDeletePanelAction] = useState<'keep' | 'disable' | 'delete'>('keep')
  const [panelNodes, setPanelNodes] = useState<PanelNode[]>([])
  const [limitForm] = Form.useForm()
  const [replaceForm] = Form.useForm()
  const loadSequence = useRef(0)

  const loadCreds = async () => {
    try {
      const res = await api.get<CredentialOut>('/credentials')
      setCreds(res.data.items || [])
    } catch {
      /* ignore */
    }
  }

  const load = async (refresh = false) => {
    const sequence = ++loadSequence.current
    setLoading(true)
    try {
      const params = {
        ...(filterCred === 'all' ? {} : { credential_id: filterCred }),
        ...(refresh ? { refresh: true } : {}),
      }
      const res = await api.get<Instance[]>('/instances', { params })
      if (sequence === loadSequence.current) setData(res.data)
      if (user?.is_admin) {
        void api
          .get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes')
          .then((panelRes) => {
            if (sequence === loadSequence.current) setPanelNodes(panelRes.data.nodes || [])
          })
          .catch(() => {
            if (sequence === loadSequence.current) setPanelNodes([])
          })
      }
    } catch (err) {
      if (sequence === loadSequence.current) message.error(getErrorMessage(err))
    } finally {
      if (sequence === loadSequence.current) setLoading(false)
    }
  }

  useEffect(() => {
    if (user?.has_credentials) {
      void loadCreds()
      void load()
    }
  }, [user?.has_credentials, filterCred])

  const runAction = async (
    inst: Instance,
    action: string,
    panelAction: 'keep' | 'disable' | 'delete' = 'keep',
  ) => {
    const key = `${inst.credential_id}/${inst.region}/${inst.name}:${action}`
    setActing(key)
    try {
      const q = { credential_id: inst.credential_id || undefined }
      if (action === 'delete') {
        const res = await api.delete(`/instances/${inst.region}/${inst.name}`, {
          params: { ...q, panel_action: panelAction },
        })
        message.success(res.data.message || '已删除')
        setData((prev) => prev.filter((row) => row !== inst))
      } else if (action === 'change-ip') {
        const res = await api.post(`/instances/${inst.region}/${inst.name}/change-ip`, null, {
          params: q,
        })
        message.success(
          `换 IP 成功：${res.data.old_ip || '-'} → ${res.data.new_ip || res.data.static_ip_name}`,
        )
        setData((prev) =>
          prev.map((row) =>
            row === inst
              ? {
                  ...row,
                  public_ip: res.data.new_ip || row.public_ip,
                  static_ip_name: res.data.static_ip_name,
                  is_static_ip: true,
                }
              : row,
          ),
        )
      } else {
        const res = await api.post(`/instances/${inst.region}/${inst.name}/${action}`, null, {
          params: q,
        })
        message.success(res.data.message || '操作已提交')
        const nextState = action === 'stop' ? 'stopping' : action === 'start' ? 'starting' : 'pending'
        setData((prev) =>
          prev.map((row) => (row === inst ? { ...row, state: nextState } : row)),
        )
      }
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setActing(null)
    }
  }

  const confirmReplace = async () => {
    if (!replaceModal) return
    const values = await replaceForm.validateFields()
    const oldInstance = replaceModal
    Modal.confirm({
      title: '再次确认换机',
      content: `确认创建 ${values.new_instance_name}、迁移节点并停止老实例 ${oldInstance.name}？`,
      okText: '确认创建并迁移',
      cancelText: '返回检查',
      okButtonProps: { danger: true },
      onOk: async () => {
        const key = `${oldInstance.credential_id}/${oldInstance.region}/${oldInstance.name}:replace`
        setActing(key)
        try {
          const payload = {
            new_instance_name: values.new_instance_name,
            bundle_id: values.bundle_id || null,
            target_region: values.target_region || null,
            enable_network_tuning: values.enable_network_tuning !== false,
          }
          const res = await api.post(
            `/instances/${oldInstance.region}/${oldInstance.name}/replace`,
            payload,
            {
              params: { credential_id: oldInstance.credential_id || undefined },
              timeout: 300000,
            },
          )
          message.success(res.data.message || '换机完成')
          setReplaceModal(null)
          replaceForm.resetFields()
          await load(true)
        } catch (err) {
          message.error(getErrorMessage(err))
          throw err
        } finally {
          setActing(null)
        }
      },
    })
  }

  if (!user?.has_credentials) {
    return (
      <Alert
        type="info"
        showIcon
        message="请先绑定 AWS 凭证"
        description={<Link to="/credentials">前往绑定</Link>}
      />
    )
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <Typography.Title level={3} style={{ margin: 0 }}>
          实例列表
        </Typography.Title>
        <Space wrap>
          <Select
            style={{ minWidth: 200 }}
            value={filterCred}
            onChange={setFilterCred}
            options={[
              { value: 'all', label: '全部凭证' },
              ...creds.map((c) => ({
                value: c.id,
                label: `${c.account_label || '凭证'} #${c.id}${c.is_default ? ' (默认)' : ''}`,
              })),
            ]}
          />
          <Button type="primary" onClick={() => navigate('/create')}>
            开通实例
          </Button>
          <Button onClick={() => void load(true)} loading={loading}>
            刷新
          </Button>
        </Space>
      </div>

      <Card>
        <Table
          rowKey={(r) => `${r.credential_id}/${r.region}/${r.name}`}
          loading={loading}
          dataSource={data}
          scroll={{ x: 1200 }}
          columns={[
            {
              title: '名称',
              dataIndex: 'name',
              render: (name: string, row) => (
                <Link to={`/instances/${row.region}/${name}?credential_id=${row.credential_id || ''}`}>
                  {name}
                </Link>
              ),
            },
            {
              title: 'AWS 账号',
              width: 140,
              render: (_, row) => row.account_label || (row.credential_id ? `#${row.credential_id}` : '-'),
            },
            {
              title: '地区',
              dataIndex: 'region',
              width: 220,
              render: (region: string) => formatRegion(region),
            },
            {
              title: '状态',
              dataIndex: 'state',
              width: 110,
              render: (s: string) => <Tag color={stateColor[s] || 'default'}>{s}</Tag>,
            },
            {
              title: '公网 IP',
              dataIndex: 'public_ip',
              width: 150,
              render: (ip: string, row) => (
                <span>
                  {ip || '-'}
                  {row.is_static_ip ? <Tag style={{ marginLeft: 6 }}>静态</Tag> : null}
                </span>
              ),
            },
            {
              title: '当月流量',
              width: 130,
              render: (_, row) => {
                const t = row.traffic
                if (!t) return '-'
                return (
                  <span style={{ color: t.over_limit ? '#cf1322' : undefined }}>
                    {t.total_gb} GB
                    {t.over_limit ? ' 超限' : ''}
                  </span>
                )
              },
            },
            {
              title: '超限关机',
              width: 90,
              render: (_, row) =>
                row.auto_stop_on_limit ? <Tag color="orange">开</Tag> : <Tag>关</Tag>,
            },
            {
              title: '实例 / 节点联动',
              width: 230,
              render: (_, row) => {
                const meta = monitorStatusMeta[row.monitor_status || 'disabled'] || {
                  label: row.monitor_status || '未知',
                  color: 'default',
                }
                const node = panelNodes.find(
                  (item) =>
                    item.id === row.xiaov2board_node_id && item.type === row.xiaov2board_node_type,
                )
                const panelGb = Number(((node?.traffic_bytes || 0) / (1024 ** 3)).toFixed(2))
                return (
                  <div>
                    <Space size={12} wrap>
                      <StatusDot color={meta.color} label={meta.label} />
                      {node ? (
                        <StatusDot
                          color={Number(node.available_status || 0) > 0 ? 'green' : 'red'}
                          label={`面板${Number(node.available_status || 0) > 0 ? '在线' : '离线'}`}
                        />
                      ) : row.xiaov2board_node_id ? (
                        <StatusDot color="orange" label="节点读取失败" />
                      ) : (
                        <StatusDot color="default" label="未绑节点" />
                      )}
                    </Space>
                    <Typography.Text type="secondary" style={{ display: 'block', fontSize: 12 }}>
                      {row.monitor_enabled
                        ? `TCP ${row.monitor_port || 443}${row.auto_change_ip ? ' · 自动换 IP' : ''}`
                        : '尚未配置'}
                    </Typography.Text>
                    {node ? (
                      <Typography.Text
                        type={node.host && row.public_ip && node.host !== row.public_ip ? 'danger' : 'secondary'}
                        style={{ display: 'block', fontSize: 12 }}
                      >
                        {node.host === row.public_ip ? 'IP 一致' : `面板 ${node.host || '-'}`} · {panelGb} GB
                      </Typography.Text>
                    ) : null}
                  </div>
                )
              },
            },
            {
              title: '操作',
              width: 430,
              fixed: 'right',
              render: (_, row) => {
                const busy = (action: string) =>
                  acting === `${row.credential_id}/${row.region}/${row.name}:${action}`
                return (
                  <Space wrap size="small">
                    <Button
                      size="small"
                      disabled={row.state === 'running'}
                      loading={busy('start')}
                      onClick={() => void runAction(row, 'start')}
                    >
                      开机
                    </Button>
                    <Button
                      size="small"
                      disabled={row.state === 'stopped'}
                      loading={busy('stop')}
                      onClick={() => void runAction(row, 'stop')}
                    >
                      关机
                    </Button>
                    <Popconfirm
                      title="确认一键更换静态 IP？"
                      description="将分配新静态 IP，并释放旧静态 IP。"
                      onConfirm={() => void runAction(row, 'change-ip')}
                    >
                      <Button size="small" loading={busy('change-ip')}>
                        换 IP
                      </Button>
                    </Popconfirm>
                    <Button
                      size="small"
                      loading={busy('replace')}
                      disabled={
                        row.xiaov2board_node_type !== 'v2node' || !row.xiaov2board_node_id
                      }
                      title={
                        row.xiaov2board_node_type === 'v2node' && row.xiaov2board_node_id
                          ? undefined
                          : '只有已绑定 v2node 的实例可以换机'
                      }
                      onClick={() => {
                        setReplaceModal(row)
                        replaceForm.setFieldsValue({
                          new_instance_name: `${row.name.slice(0, 60)}-new`,
                          bundle_id: undefined,
                          target_region: undefined,
                          enable_network_tuning: true,
                        })
                      }}
                    >
                      换机
                    </Button>
                    <Button
                      size="small"
                      onClick={() => {
                        setLimitModal(row)
                        limitForm.setFieldsValue({
                          monthly_limit_gb: row.monthly_limit_gb,
                          auto_stop_on_limit: !!row.auto_stop_on_limit,
                          note: row.note,
                        })
                      }}
                    >
                      限额
                    </Button>
                    <Button
                      size="small"
                      type="link"
                      onClick={() =>
                        navigate(
                          `/instances/${row.region}/${row.name}?credential_id=${row.credential_id || ''}`,
                        )
                      }
                    >
                      监控设置
                    </Button>
                    <Button
                      size="small"
                      danger
                      loading={busy('delete')}
                      onClick={() => {
                        setDeleteModal(row)
                        setDeletePanelAction(row.xiaov2board_node_id ? 'disable' : 'keep')
                      }}
                    >
                      删除
                    </Button>
                  </Space>
                )
              },
            },
          ]}
        />
      </Card>

      <Modal
        title={limitModal ? `限额与超限策略 - ${limitModal.name}` : '设置'}
        open={!!limitModal}
        onCancel={() => setLimitModal(null)}
        onOk={async () => {
          if (!limitModal) return
          const values = await limitForm.validateFields()
          try {
            const res = await api.patch<Instance>(
              `/instances/${limitModal.region}/${limitModal.name}/settings`,
              values,
              { params: { credential_id: limitModal.credential_id || undefined } },
            )
            message.success('已保存')
            setLimitModal(null)
            setData((prev) => prev.map((row) => (row === limitModal ? res.data : row)))
          } catch (err) {
            message.error(getErrorMessage(err))
          }
        }}
      >
        <Form form={limitForm} layout="vertical">
          <Form.Item
            name="monthly_limit_gb"
            label="月流量限额（GB）"
            tooltip="基于 NetworkIn+Out 估算。清空表示不单独限制。"
          >
            <InputNumber min={0} step={1} style={{ width: '100%' }} placeholder="例如 1024" />
          </Form.Item>
          <Form.Item
            name="auto_stop_on_limit"
            label="超限后自动关机"
            valuePropName="checked"
            extra="默认关闭：仅告警。勾选后，采集任务发现超限且实例运行中时会自动 stop。"
          >
            <Switch checkedChildren="开启" unCheckedChildren="仅告警" />
          </Form.Item>
          <Form.Item name="note" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={replaceModal ? `一键换机 - ${replaceModal.name}` : '一键换机'}
        open={!!replaceModal}
        okText="下一步：再次确认"
        okButtonProps={{ danger: true }}
        onCancel={() => {
          setReplaceModal(null)
          replaceForm.resetFields()
        }}
        onOk={() => confirmReplace()}
      >
        {replaceModal ? (
          <>
            <Card size="small" style={{ marginBottom: 16 }}>
              <Typography.Text strong>老机规格</Typography.Text>
              <div>区域：{formatRegion(replaceModal.region)}</div>
              <div>套餐：{replaceModal.bundle_id || '-'}</div>
              <div>镜像：{replaceModal.blueprint_name || replaceModal.blueprint_id || '-'}</div>
            </Card>
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message="换机前请确认"
              description={
                <ul style={{ margin: '8px 0 0', paddingLeft: 20 }}>
                  <li>新机会产生新的费用。</li>
                  <li>老机只会被停止，不会删除；确认新机稳定后需你手动删除老机以释放静态 IP。</li>
                  <li>客户端订阅中的节点地址会更新为新 IP。</li>
                </ul>
              }
            />
            <Form form={replaceForm} layout="vertical">
              <Form.Item
                name="new_instance_name"
                label="新实例名称"
                rules={[
                  { required: true, message: '请输入新实例名称' },
                  {
                    pattern: /^[a-zA-Z0-9][a-zA-Z0-9-]*$/,
                    message: '只能使用字母、数字和连字符，并以字母或数字开头',
                  },
                  { max: 64, message: '实例名称不能超过 64 个字符' },
                ]}
              >
                <Input maxLength={64} />
              </Form.Item>
              <Form.Item name="target_region" label="目标区域（留空则与老机相同）">
                <Input placeholder={replaceModal.region} />
              </Form.Item>
              <Form.Item name="bundle_id" label="新机套餐（留空则克隆老机）">
                <Input placeholder={replaceModal.bundle_id || undefined} />
              </Form.Item>
              <Form.Item
                name="enable_network_tuning"
                label="启用网络调优"
                valuePropName="checked"
              >
                <Switch />
              </Form.Item>
            </Form>
          </>
        ) : null}
      </Modal>

      <Modal
        title={deleteModal ? `删除实例 - ${deleteModal.name}` : '删除实例'}
        open={!!deleteModal}
        okText="确认删除"
        okButtonProps={{ danger: true, loading: Boolean(deleteModal && acting?.endsWith(':delete')) }}
        onCancel={() => setDeleteModal(null)}
        onOk={async () => {
          if (!deleteModal) return
          await runAction(deleteModal, 'delete', deletePanelAction)
          setDeleteModal(null)
        }}
      >
        <Alert
          type="warning"
          showIcon
          message="实例及关联静态 IP 将被删除，操作不可恢复"
          style={{ marginBottom: 16 }}
        />
        {deleteModal?.xiaov2board_node_id ? (
          <>
            <Typography.Paragraph>
              此实例绑定了节点 {deleteModal.xiaov2board_node_type}#{deleteModal.xiaov2board_node_id}，请选择节点处理方式：
            </Typography.Paragraph>
            <Radio.Group
              value={deletePanelAction}
              onChange={(event) => setDeletePanelAction(event.target.value)}
            >
              <Space direction="vertical">
                <Radio value="disable">停用面板节点（推荐，可恢复）</Radio>
                <Radio value="delete">同时删除面板节点</Radio>
                <Radio value="keep">保留面板节点</Radio>
              </Space>
            </Radio.Group>
          </>
        ) : (
          <Typography.Text type="secondary">此实例未绑定面板节点。</Typography.Text>
        )}
      </Modal>
    </Space>
  )
}
