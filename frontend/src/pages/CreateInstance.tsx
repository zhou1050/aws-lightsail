import {
  Alert,
  Button,
  Card,
  Checkbox,
  Divider,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Table,
  Tag,
  Select,
  Switch,
  message,
} from 'antd'
import { isAxiosError } from 'axios'
import PageHeader, { FORM_MAX_WIDTH, PageContainer } from '../components/PageHeader'
import RegionManager from '../components/RegionManager'
import QuotaRequests from '../components/QuotaRequests'
import StartupScriptHints from '../components/StartupScriptHints'
import VariablesEditor, { rowsToVariables } from '../components/VariablesEditor'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import api, { CredentialItem, CredentialOut, getErrorMessage } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegionOption } from '../utils/regions'

import { batchNames, MAX_BATCH_SIZE, runBatch } from '../utils/batchCreate'

interface CreateResult {
  message: string
  firewall_ok: boolean
  static_ip_name: string | null
}

interface BatchRow {
  name: string
  status: 'pending' | 'success' | 'warning' | 'error'
  message?: string
}

const batchStatus = {
  pending: { label: '等待结果', color: 'processing' },
  success: { label: '创建成功', color: 'success' },
  warning: { label: '已创建，配置需处理', color: 'warning' },
  error: { label: '请求报错', color: 'error' },
}

interface Region {
  name: string
  display_name: string
}
interface Bundle {
  bundle_id: string
  name: string
  price?: number
  cpu_count?: number
  ram_size_in_gb?: number
  transfer_per_month_in_gb?: number
  is_active: boolean
}
interface Blueprint {
  blueprint_id: string
  name: string
  platform?: string
  group?: string
  type?: string
  version?: string
  is_active: boolean
}
interface PanelNode {
  id: number
  type: string
  name?: string | null
  host?: string | null
  available_status?: number | null
  bound_instance?: { region: string; name: string } | null
}

/** 镜像下拉文案：必须带上版本，否则多个 Ubuntu/Debian 会显示成同一项 */
function blueprintLabel(b: Blueprint): string {
  const parts: string[] = [b.name || b.blueprint_id]
  if (b.version) parts.push(b.version)
  if (b.type && b.type !== 'os') parts.push(b.type)
  if (b.group && b.group !== b.name) parts.push(b.group)
  // 平台对同类 OS 往往相同，放最后作参考
  if (b.platform) parts.push(b.platform)
  // 同名同版本时用 blueprint_id 区分（极少数情况）
  const base = parts.join(' · ')
  return `${base}  (${b.blueprint_id})`
}

export default function CreateInstancePage() {
  const { user } = useAuth()
  const [form] = Form.useForm()
  const catalogSequence = useRef(0)
  const [creds, setCreds] = useState<CredentialItem[]>([])
  const [regions, setRegions] = useState<Region[]>([])
  const [bundles, setBundles] = useState<Bundle[]>([])
  const [blueprints, setBlueprints] = useState<Blueprint[]>([])
  const [panelNodes, setPanelNodes] = useState<PanelNode[]>([])
  const [catalogWarning, setCatalogWarning] = useState('')
  const [loadingMeta, setLoadingMeta] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [selectedPlatform, setSelectedPlatform] = useState<string | undefined>()
  const selectedCredentialId = Form.useWatch('credential_id', form)
  const selectedNodeBinding = Form.useWatch('node_binding', form)
  const navigate = useNavigate()
  const batch = Form.useWatch('create_mode', form) === 'batch'
  const prefix = Form.useWatch('instance_name', form)
  const start = Form.useWatch('batch_start', form)
  const count = Form.useWatch('batch_count', form)
  const names = batch ? batchNames(prefix || '', start, count) : []
  const [batchRows, setBatchRows] = useState<BatchRow[] | null>(null)
  const batchPayload = useRef<Record<string, unknown> | null>(null)
  const batchRunning = useRef(false)

  useEffect(() => {
    if (!submitting || !batch) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [batch, submitting])

  const selectedBoundNode = panelNodes.find(
    (node) => `${node.type}:${node.id}` === selectedNodeBinding,
  )

  useEffect(() => {
    if (!user?.has_credentials) return
    void (async () => {
      try {
        const cRes = await api.get<CredentialOut>('/credentials')
        const items = cRes.data.items || []
        setCreds(items)
        const defaultId = items.find((c) => c.is_default)?.id || items[0]?.id
        if (defaultId) {
          form.setFieldsValue({ credential_id: defaultId })
          await loadRegions(defaultId)
        }
      } catch (err) {
        message.error(getErrorMessage(err))
      }
    })()
  }, [user?.has_credentials])

  useEffect(() => {
    if (!user?.is_admin) return
    void api.get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes')
      .then((res) => setPanelNodes(res.data.nodes || []))
      .catch(() => setPanelNodes([]))
  }, [user?.is_admin])

  const loadRegions = async (credentialId: number) => {
    catalogSequence.current++
    setBundles([])
    setBlueprints([])
    setLoadingMeta(false)
    form.setFieldsValue({ region: undefined, blueprint_id: undefined, bundle_id: undefined })
    try {
      const res = await api.get<Region[]>('/catalog/regions', {
        params: { credential_id: credentialId },
      })
      if (form.getFieldValue('credential_id') !== credentialId) return
      setRegions(res.data)
      setCatalogWarning('')
      setBundles([])
      setBlueprints([])
      form.setFieldsValue({ region: undefined, blueprint_id: undefined, bundle_id: undefined })
    } catch (err) {
      message.error(getErrorMessage(err))
    }
  }

  const loadCatalog = async (region: string, credentialId: number) => {
    const sequence = ++catalogSequence.current
    setLoadingMeta(true)
    setBundles([])
    setBlueprints([])
    setCatalogWarning('')
    form.setFieldsValue({ blueprint_id: undefined, bundle_id: undefined, password: undefined, password_confirm: undefined })
    setSelectedPlatform(undefined)
    try {
      const status = await api.get<{ name: string; status: string }[]>(`/credentials/${credentialId}/regions`)
        .then((response) => response.data.find((item) => item.name === region)?.status)
        .catch(() => undefined)
      if (sequence !== catalogSequence.current) return
      if (status && ['DISABLED', 'ENABLING', 'DISABLING'].includes(status)) {
        setCatalogWarning(status === 'DISABLED'
          ? '该凭证尚未启用此区域，请进入「区域管理」启用。'
          : '该区域正在变更，请在「区域管理」等待已启用后再选择套餐。')
        return
      }
      const [bRes, pRes] = await Promise.all([
        api.get<Bundle[]>('/catalog/bundles', { params: { region, credential_id: credentialId } }),
        api.get<Blueprint[]>('/catalog/blueprints', {
          params: { region, credential_id: credentialId },
        }),
      ])
      if (sequence !== catalogSequence.current) return
      setBundles(bRes.data.filter((b) => b.is_active !== false))
      const bps = pRes.data.filter((b) => b.is_active !== false)
      bps.sort((a, c) => {
        // OS 优先，再按名称+版本
        const score = (x: Blueprint) => (x.type === 'os' ? 0 : 1)
        const s = score(a) - score(c)
        if (s !== 0) return s
        const na = `${a.name || ''} ${a.version || ''}`.toLowerCase()
        const nc = `${c.name || ''} ${c.version || ''}`.toLowerCase()
        return na.localeCompare(nc)
      })
      setBlueprints(bps)
    } catch (err) {
      if (sequence === catalogSequence.current) message.error(getErrorMessage(err))
    } finally {
      if (sequence === catalogSequence.current) setLoadingMeta(false)
    }
  }

  const runCreationBatch = async (requestedNames: string[], payload: Record<string, unknown>, retry = false) => {
    if (batchRunning.current || !requestedNames.length) return
    batchRunning.current = true
    try {
      if (retry) setBatchRows((rows) => rows?.map((row) => requestedNames.includes(row.name)
        ? { ...row, status: 'pending', message: '正在核对 AWS 状态并重试' } : row) ?? null)
      await runBatch(
        requestedNames,
        async (name) => {
          try {
            const response = await api.post<CreateResult>('/instances', {
              ...payload, instance_name: name, retry_only_if_missing: retry,
            }, { timeout: 600000 })
            return response.data
          } catch (reason) {
            const detail = isAxiosError(reason) ? reason.response?.data?.detail : null
            if (retry && detail?.code === 'InstanceAlreadyExists') {
              return { firewall_ok: false, static_ip_name: null, message: String(detail.message) }
            }
            throw reason
          }
        },
        (index, result) => {
          const details: Omit<BatchRow, 'name'> = result.status === 'fulfilled'
            ? {
              status: !result.value.firewall_ok || (payload.allocate_static_ip && !result.value.static_ip_name)
                ? 'warning' : 'success',
              message: result.value.message,
            }
            : { status: 'error', message: getErrorMessage(result.reason) }
          setBatchRows((rows) => rows?.map((row) => row.name === requestedNames[index] ? { ...row, ...details } : row) ?? null)
        },
      )
    } finally {
      batchRunning.current = false
    }
  }

  const retryFailed = async (requestedNames: string[]) => {
    if (submitting || batchRunning.current || !batchPayload.current) return
    const failedNames = requestedNames.filter((name) => batchRows?.some((row) => row.name === name && row.status === 'error'))
    if (!failedNames.length) return
    setSubmitting(true)
    try {
      await runCreationBatch(failedNames, batchPayload.current, true)
    } finally {
      setSubmitting(false)
    }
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
    <PageContainer maxWidth={FORM_MAX_WIDTH}>
      <PageHeader
        title="开通实例"
        subtitle="按顺序填写：服务器 → 登录与网络 → 节点联动 → 探测与自愈 → 开机脚本。节点参数本身请在 Xiaov2board 面板上配置。"
      />
      <Card>
        <Form
          form={form}
          layout="vertical"
          disabled={submitting}
          initialValues={{
            create_mode: 'single',
            batch_count: 2,
            batch_start: 1,
            allocate_static_ip: true,
            open_all_ports: true,
            startup_script_mode: 'once',
            monitor_enabled: false,
            monitor_port: 443,
            monitor_failure_threshold: 3,
            monitor_cooldown_minutes: 360,
            auto_change_ip: false,
            takeover_bound_node: false,
          }}
          onFinish={async (values) => {
            setSubmitting(true)
            try {
              const {
                password_confirm: _confirm,
                node_binding: nodeBinding,
                variable_rows: variableRows,
                create_mode: createMode,
                batch_count: batchCount,
                batch_start: batchStart,
                ...payload
              } = values
              const variables = rowsToVariables(variableRows)
              if (Object.keys(variables).length) payload.startup_variables = variables
              if (createMode !== 'batch' && nodeBinding) {
                const [nodeType, nodeId] = String(nodeBinding).split(':')
                payload.xiaov2board_node_type = nodeType
                payload.xiaov2board_node_id = Number(nodeId)
              }
              if (selectedPlatform) payload.platform = selectedPlatform
              // 未填写时不要传 password 字段，让后端走默认行为
              if (!payload.password) delete payload.password
              if (!payload.startup_script) delete payload.startup_script
              if (createMode === 'batch') {
                const requestedNames = batchNames(payload.instance_name, batchStart, batchCount)
                if (!requestedNames.length) throw new Error('请检查批量名称和编号')
                setBatchRows(requestedNames.map((name) => ({ name, status: 'pending' })))
                const originalPayload: Record<string, unknown> = structuredClone({
                  ...payload, takeover_bound_node: false, auto_change_ip: false,
                })
                batchPayload.current = originalPayload
                await runCreationBatch(requestedNames, originalPayload)
                return
              }
              const res = await api.post<CreateResult>('/instances', payload, { timeout: 300000 })
              message.success(res.data.message || '创建请求已提交')
              navigate('/instances')
            } catch (err) {
              message.error(getErrorMessage(err))
            } finally {
              setSubmitting(false)
            }
          }}
        >
          <Divider orientation="left" style={{ marginTop: 0 }}>1. 服务器</Divider>
          <Form.Item
            name="credential_id"
            label="使用的 AWS 凭证"
            rules={[{ required: true, message: '请选择凭证' }]}
          >
            <Select
              options={creds.map((c) => ({
                value: c.id,
                label: `${c.account_label || '凭证'} #${c.id}${c.is_default ? ' (默认)' : ''} · ${c.access_key_masked}`,
              }))}
              onChange={(v) => void loadRegions(v)}
            />
          </Form.Item>

          <Form.Item name="region" label="地区" rules={[{ required: true, message: '请选择地区' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="选择 Lightsail 地区"
              options={regions.map((r) => ({
                value: r.name,
                label: formatRegionOption(r.name, r.display_name),
              }))}
              onChange={(v) => {
                const cid = form.getFieldValue('credential_id')
                if (cid) void loadCatalog(v, cid)
              }}
            />
          </Form.Item>

          {catalogWarning && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={catalogWarning} />}
          {selectedCredentialId && <div style={{ marginBottom: 24 }}>
            <RegionManager
              key={selectedCredentialId}
              credentialId={selectedCredentialId}
              label={creds.find((item) => item.id === selectedCredentialId)?.account_label || undefined}
              onCloseReady={(enabled) => {
                const region = form.getFieldValue('region')
                if (region && enabled.includes(region)) void loadCatalog(region, selectedCredentialId)
              }}
            />
          </div>}

          <Form.Item name="create_mode" label="开通方式">
            <Radio.Group>
              <Radio.Button value="single">单台</Radio.Button>
              <Radio.Button value="batch">批量</Radio.Button>
            </Radio.Group>
          </Form.Item>

          <Form.Item
            name="instance_name"
            label={batch ? "名称前缀" : "实例名称"}
            rules={[
              { required: true, message: '请输入名称' },
              { min: batch ? 1 : 2, max: 64, message: '请检查名称长度' },
              {
                pattern: /^[a-zA-Z0-9][a-zA-Z0-9-]*$/,
                message: '仅字母数字和连字符，且以字母或数字开头',
              },
            ]}
          >
            <Input placeholder={batch ? 'sg' : 'my-instance'} />
          </Form.Item>

          {batch && (
            <>
              <Form.Item name="batch_start" label="起始编号" rules={[
                { required: true, type: 'integer', min: 1, max: 999999, message: '请输入 1–999999 的整数' },
              ]}>
                <InputNumber min={1} max={999999} precision={0} />
              </Form.Item>
              <Form.Item name="batch_count" label="开通数量" rules={[
                { required: true, type: 'integer', min: 2, max: MAX_BATCH_SIZE, message: `请输入 2–${MAX_BATCH_SIZE} 的整数` },
              ]}>
                <InputNumber min={2} max={MAX_BATCH_SIZE} precision={0} />
              </Form.Item>
              {!!names.length && <Alert
                type="info"
                style={{ marginBottom: 16 }}
                message={`将开通 ${names.length} 台 · ${names[0]} 至 ${names[names.length - 1]}`}
              />}
              {prefix && !names.length && <Alert
                type="warning"
                style={{ marginBottom: 16 }}
                message="请检查名称前缀、编号和数量，生成的名称最多 64 个字符。"
              />}
            </>
          )}

          <Form.Item
            name="blueprint_id"
            label="系统镜像"
            rules={[{ required: true, message: '请选择镜像' }]}
          >
            <Select
              showSearch
              loading={loadingMeta}
              optionFilterProp="label"
              placeholder="Ubuntu / Debian / Windows ..."
              options={blueprints.map((b) => ({
                value: b.blueprint_id,
                label: blueprintLabel(b),
              }))}
              onChange={(v) => {
                const bp = blueprints.find((b) => b.blueprint_id === v)
                setSelectedPlatform(bp?.platform)
              }}
            />
          </Form.Item>

          <Form.Item name="bundle_id" label="套餐" rules={[{ required: true, message: '请选择套餐' }]}>
            <Select
              showSearch
              loading={loadingMeta}
              optionFilterProp="label"
              placeholder="nano / micro / small ..."
              options={bundles.map((b) => ({
                value: b.bundle_id,
                label: `${b.name} · $${b.price ?? '?'}/月 · ${b.cpu_count ?? '?'} vCPU · ${
                  b.ram_size_in_gb ?? '?'
                } GB · 流量 ${b.transfer_per_month_in_gb ?? '?'} GB`,
              }))}
            />
          </Form.Item>

          <Divider orientation="left">2. 登录与网络</Divider>
          <Form.Item
            name="password"
            label="自定义密码"
            extra={
              selectedPlatform && selectedPlatform.toUpperCase().includes('WIN')
                ? '可选。将设置 Windows Administrator 密码，实例首次启动后生效。'
                : '可选。将为 root 与常见默认用户设置登录密码，并开启 SSH 密码认证；首次启动后生效。'
            }
            rules={[
              { required: batch, message: '请输入本批实例共用的密码' },
              {
                validator: async (_, value) => {
                  if (!value) return
                  if (String(value).length < 8 || String(value).length > 64) {
                    throw new Error('密码长度需为 8-64 位')
                  }
                  if (String(value) !== String(value).trim()) {
                    throw new Error('密码不能包含首尾空格')
                  }
                },
              },
            ]}
          >
            <Input.Password
              placeholder={batch ? '输入本批实例共用的密码' : '留空则自动生成强密码，创建后可在实例详情页查看'}
              autoComplete="new-password"
            />
          </Form.Item>

          <Form.Item
            name="password_confirm"
            label="确认密码"
            dependencies={["password"]}
            rules={[
              ({ getFieldValue }) => ({
                validator: async (_, value) => {
                  const pwd = getFieldValue('password')
                  if (!pwd && !value) return
                  if (pwd && !value) throw new Error('请再次输入密码')
                  if (pwd !== value) throw new Error('两次输入的密码不一致')
                },
              }),
            ]}
          >
            <Input.Password placeholder="再次输入自定义密码" autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="open_all_ports"
            label="开放全部防火墙端口"
            valuePropName="checked"
            extra="默认开启。创建后自动放行所有协议 0-65535（任意 IPv4/IPv6），并保留 Lightsail 浏览器 SSH/RDP。"
          >
            <Switch />
          </Form.Item>

          <Form.Item
            name="allocate_static_ip"
            label="自动分配并绑定静态 IP"
            valuePropName="checked"
            extra="建议开启。一键换 IP 与删除清理均基于静态 IP。"
          >
            <Switch />
          </Form.Item>

          {!batch && <>
          <Divider orientation="left">3. 节点联动</Divider>
          {user?.is_admin ? (
            <Form.Item
              name="node_binding"
              label="创建后绑定现有 Xiaov2board 节点"
              extra="节点本身的协议/伪装参数请先在 Xiaov2board 面板上配置好。一台 Lightsail 实例只能绑定一个节点；创建成功后会把节点地址同步为新实例的公网 IP（若节点 host 是域名，则改联动的 DNS 记录）。"
            >
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder={panelNodes.length ? '可选：选择一个现有节点' : '请先到面板创建节点'}
                options={panelNodes.map((node) => ({
                  value: `${node.type}:${node.id}`,
                  label: `${Number(node.available_status || 0) > 0 ? '在线' : '离线'} · ${node.name || '节点'} · ${node.type}#${node.id} · ${node.host || '-'}${node.bound_instance ? ` · 已绑定 ${node.bound_instance.region}/${node.bound_instance.name}` : ''}`,
                }))}
                onChange={() => form.setFieldValue('takeover_bound_node', false)}
              />
            </Form.Item>
          ) : null}
          {user?.is_admin && selectedBoundNode?.bound_instance ? (
            <>
              <Form.Item name="takeover_bound_node" valuePropName="checked">
                <Checkbox>
                  接管该节点（会从原实例 {selectedBoundNode.bound_instance.region}/
                  {selectedBoundNode.bound_instance.name} 解绑）
                </Checkbox>
              </Form.Item>
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 24 }}
                message="迁移完成后必须停止或删除旧实例"
                description="否则新旧两台机器会同时以同一 node_id 向面板上报，导致流量统计和在线人数错乱。"
              />
            </>
          ) : null}

          </>}

          <Divider orientation="left">{batch ? '3. 探测' : '4. 探测与自愈'}</Divider>
          <Form.Item name="monitor_enabled" label="创建后开启 TCP 定时探测" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item name="monitor_port" label="节点 TCP 端口">
            <InputNumber min={1} max={65535} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="monitor_failure_threshold" label="连续失败阈值">
            <InputNumber min={2} max={10} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="monitor_cooldown_minutes" label="自动换 IP 冷却（分钟）">
            <InputNumber min={30} max={10080} style={{ width: '100%' }} />
          </Form.Item>
          {!batch && <Form.Item
            name="auto_change_ip"
            label="判定入口被封后自动换 IP"
            valuePropName="checked"
            extra="TCP 连续失败但面板心跳仍在线时触发：更换 AWS 静态 IP（节点 host 是域名则改联动的 DNS 记录）。两路信号都失败只告警，不会换 IP。"
            dependencies={["monitor_enabled", "node_binding", "allocate_static_ip"]}
            rules={[
              ({ getFieldValue }) => ({
                validator: async (_, enabled) => {
                  if (!enabled) return
                  if (!getFieldValue('monitor_enabled')) throw new Error('请先开启 TCP 定时探测')
                  if (!getFieldValue('node_binding')) throw new Error('请先选择现有面板节点')
                  if (!getFieldValue('allocate_static_ip')) throw new Error('请开启静态 IP')
                },
              }),
            ]}
          >
            <Switch />
          </Form.Item>}

          <Divider orientation="left">{batch ? '4. 开机脚本' : '5. 开机脚本'}</Divider>
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="不填就用「面板与集成 → 开机脚本模板」里的全局模板"
            description={batch
              ? '脚本和自定义变量用于本批所有实例，实例名称变量会按每台机器分别代入。'
              : '模板里的 {{PANEL_URL}}、{{SERVER_TOKEN}}、{{NODE_ID}} 会在创建时自动代入（节点 ID 来自上面选的面板节点）。只有这台要不一样时才需要填写下面的内容。'}
          />
          <StartupScriptHints />
          <Form.Item
            label={batch ? '本批实例的变量（可选）' : '本实例的变量（可选，覆盖全局同名变量）'}
            extra="例如 FORCE_PROFILE=4、MODE=3。"
          >
            <VariablesEditor />
          </Form.Item>
          <Form.Item
            name="startup_script"
            label={batch ? '本批实例的开机脚本（可选，留空 = 跟随全局模板）' : '本实例自己的开机脚本（可选，留空 = 跟随全局模板）'}
            extra="可以只写一行命令，例如 wget -qO x.sh {{URL}} && bash x.sh 模式={{MODE|1}}。通过 AWS Lightsail user data 注入并加密保存；换机时会继承。体积按字节校验：首次启动约 14KB，每次开机约 10KB。"
          >
            <Input.TextArea
              rows={8}
              maxLength={14000}
              showCount
              spellCheck={false}
              style={{ fontFamily: 'monospace' }}
              placeholder={'留空则使用全局默认模板\n或填写：wget -qO /root/setup.sh https://.../setup.sh && bash /root/setup.sh 模式=1'}
            />
          </Form.Item>
          <Form.Item
            name="startup_script_mode"
            label="脚本运行方式（仅本实例自己的脚本生效）"
            extra="Windows 仅支持首次启动；Linux 可安装为 systemd 服务，在每次开机时执行。"
          >
            <Select
              options={[
                { value: 'once', label: '仅首次启动执行' },
                {
                  value: 'every_boot',
                  label: 'Linux 每次开机执行',
                  disabled: Boolean(selectedPlatform?.toUpperCase().includes('WIN')),
                },
              ]}
            />
          </Form.Item>

          <Button type="primary" htmlType="submit" loading={submitting} disabled={batch && !names.length} block>
            {batch ? `批量创建 ${names.length || ''} 台` : '创建'}
          </Button>
        </Form>
      </Card>
      {batchRows && <Modal
        open
        title={submitting ? '正在批量开通' : '批量开通结果'}
        width={780}
        closable={!submitting}
        maskClosable={false}
        keyboard={!submitting}
        onCancel={() => { setBatchRows(null); batchPayload.current = null }}
        footer={submitting ? null : [
          <Button key="retry" disabled={!batchRows.some((row) => row.status === 'error')}
            onClick={() => void retryFailed(batchRows.filter((row) => row.status === 'error').map((row) => row.name))}>
            重试失败项（{batchRows.filter((row) => row.status === 'error').length} 台）
          </Button>,
          <Button key="close" onClick={() => { setBatchRows(null); batchPayload.current = null }}>关闭</Button>,
          <Button key="list" type="primary" onClick={() => navigate('/instances')}>查看实例列表</Button>,
        ]}
      >
        <Alert
          showIcon
          type={batchRows.some((row) => row.status === 'error' || row.status === 'warning') ? 'warning' : 'info'}
          style={{ marginBottom: 16 }}
          message={`已处理 ${batchRows.filter((row) => row.status !== 'pending').length} / ${batchRows.length} 台`}
          description={submitting
            ? '请保持页面打开，剩余请求会陆续提交。'
            : batchRows.some((row) => row.status === 'error')
              ? '可重试请求报错项。重试前会向 AWS 核对同名实例，已存在则跳过创建；已创建但配置需处理的实例请点击查看实例。'
              : undefined}
        />
        {!submitting && selectedCredentialId && batchRows.some((row) => /quota|配额/i.test(row.message || '')) && <div style={{ marginBottom: 16 }}>
          <QuotaRequests credentialId={selectedCredentialId}
            label={creds.find((c) => c.id === selectedCredentialId)?.account_label || undefined}
            initialRegion={form.getFieldValue('region')} />
        </div>}
        <Table
          size="small"
          rowKey="name"
          dataSource={batchRows}
          pagination={false}
          scroll={{ y: 360 }}
          columns={[
            { title: '实例名称', dataIndex: 'name' },
            { title: '结果', dataIndex: 'status', width: 150,
              render: (status: BatchRow['status']) => <Tag color={batchStatus[status].color}>{batchStatus[status].label}</Tag> },
            { title: '详情', dataIndex: 'message' },
            { title: '操作', width: 140, render: (_, row: BatchRow) => <>
              {row.status === 'error' && <Button size="small" disabled={submitting}
                onClick={() => void retryFailed([row.name])}>重试</Button>}
              {row.status !== 'pending' && <Button size="small" type="link" disabled={submitting}
                onClick={() => navigate(`/instances/${batchPayload.current?.region}/${row.name}?credential_id=${batchPayload.current?.credential_id || ''}`)}>
                查看实例
              </Button>}
            </> },
          ]}
        />
      </Modal>}
    </PageContainer>
  )
}
