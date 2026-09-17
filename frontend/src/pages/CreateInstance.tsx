import {
  Alert,
  Button,
  Card,
  Checkbox,
  Divider,
  Form,
  Input,
  InputNumber,
  Select,
  Switch,
  Typography,
  message,
  Space,
} from 'antd'
import PageHeader, { FORM_MAX_WIDTH, PageContainer } from '../components/PageHeader'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import api, {
  CredentialItem,
  CredentialOut,
  DnsmgrDomain,
  DnsmgrRecord,
  SniEntry,
  V2NodeConfigHealth,
  getErrorMessage,
} from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatRegionOption } from '../utils/regions'
import {
  buildTargetHostname,
  matchingARecords,
  recordValueText,
  subdomainError,
} from '../utils/instanceDomain'
import { filterSniOption, sniEntryOption } from '../utils/nodeSni'
import {
  availableTemplateSni,
  templateBlockReason,
  templateFixedSniWarning,
  templateLaunchFields,
  templateOptions,
  templateRequirementText,
  templateSniRules,
} from '../utils/nodeTemplates'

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
  group_id?: number[] | null
  name?: string | null
  host?: string | null
  port?: number | string | null
  server_port?: number | null
  protocol?: string | null
  network?: string | null
  tls?: number | null
  listen_ip?: string | null
  flow?: string | null
  trusted_x_forwarded_for?: string[] | null
  network_settings?: Record<string, unknown> | null
  tls_settings?: Record<string, unknown> | null
  tags?: string[] | null
  show?: number | boolean | null
  available_status?: number | null
  bound_instance?: { region: string; name: string } | null
  is_template?: boolean
  config_health?: V2NodeConfigHealth | null
  template_requirements?: {
    cert_mode?: string | null
    needs_domain: boolean
    needs_reality_sni: boolean
    has_fixed_reality_sni?: boolean
  } | null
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

function autoDeployBlockReason(node?: PanelNode): string | null {
  if (!node) return '请先选择一个 v2node 节点或节点模板。'
  if (node.type !== 'v2node') return '自动部署只支持现有 v2node 节点或 v2node 模板。'
  const protocol = String(node.protocol || '').trim().toLowerCase()
  if (protocol === 'ssr') return 'ssr 不在 v2node 协议表内，不支持自动部署。'
  if (node.listen_ip === '127.0.0.1') {
    if (protocol !== 'vless') return 'Nginx 掩护模板必须设置 protocol=vless。'
    if (Number(node.tls) !== 1) return 'Nginx 掩护模板必须设置 tls=1（真实证书）。'
    if (Number(node.port) !== 443 || Number(node.server_port) !== 443) {
      return 'Nginx 掩护模板的 port 和 server_port 都必须是 443。'
    }
    if (node.network !== 'xhttp') return 'Nginx 掩护模板必须设置 network=xhttp。'
    if (node.network_settings?.mode !== 'packet-up') {
      return 'Nginx 掩护模板必须设置 network_settings.mode=packet-up。'
    }
    const path = String(node.network_settings?.path || '')
    if (
      path === '/'
      || !/^\/[A-Za-z0-9._~/-]+$/.test(path)
      || path.includes('//')
      || path.split('/').some((part) => part === '.' || part === '..')
    ) {
      return 'Nginx 掩护模板必须设置非根且字符安全的 network_settings.path。'
    }
    const trusted = node.trusted_x_forwarded_for ?? node.network_settings?.trusted_x_forwarded_for
    if (!Array.isArray(trusted) || !trusted.includes('X-V2Node-Proxy')) {
      return 'Nginx 掩护模板的 trusted_x_forwarded_for 必须包含 X-V2Node-Proxy。'
    }
    const certMode = node.tls_settings?.cert_mode
    if (certMode !== 'dns' && certMode !== 'http') {
      return 'Nginx 掩护模板的 tls_settings.cert_mode 必须是 dns 或 http。'
    }
    return null
  }
  if (Number(node.tls) === 2) {
    if (protocol !== 'vless') return '自动部署只支持 protocol=vless 的 REALITY 模板。'
    if (node.listen_ip !== '0.0.0.0') {
      return 'REALITY 直连模板必须设置 listen_ip=0.0.0.0。'
    }
    if (Number(node.port) !== 443 || Number(node.server_port) !== 443) {
      return '模板的客户端 port 和后端 server_port 都必须是 443。'
    }
    const flow = String(node.flow || '').trim()
    if (node.network === 'xhttp') {
      if (flow) return 'XHTTP+REALITY 模板不能设置 flow。'
      const mode = node.network_settings?.mode
      if (mode !== 'auto' && mode !== 'packet-up') {
        return 'XHTTP 模板的 network_settings.mode 必须是 auto 或 packet-up。'
      }
      return null
    }
    if (node.network === 'tcp') {
      if (flow !== 'xtls-rprx-vision') {
        return 'TCP+REALITY 模板必须设置 flow=xtls-rprx-vision。'
      }
      const header = node.network_settings?.header
      if (
        !header
        || typeof header !== 'object'
        || Array.isArray(header)
        || (header as Record<string, unknown>).type !== 'none'
      ) {
        return 'TCP+REALITY+Vision 模板必须设置 network_settings.header.type=none。'
      }
      return null
    }
    return '自动部署只支持 XHTTP 或 TCP+Vision 的 REALITY 直连模板。'
  }

  const supportedProtocols = [
    'shadowsocks', 'vmess', 'vless', 'trojan', 'tuic', 'hysteria2', 'anytls',
  ]
  if (!supportedProtocols.includes(protocol)) {
    return '通用直连自动部署只支持 shadowsocks、vmess、vless、trojan、tuic、hysteria2、anytls。'
  }
  if (node.listen_ip !== '0.0.0.0') {
    return '通用直连模板必须设置 listen_ip=0.0.0.0。'
  }
  const listenPort = Number(node.server_port)
  if (!Number.isInteger(listenPort) || listenPort < 1 || listenPort > 65535) {
    return '通用直连模板的 server_port 必须在 1-65535 之间。'
  }
  if (node.tls !== 0 && node.tls !== 1) return '通用直连模板的 tls 必须是 0 或 1。'
  const tls = node.tls
  const requiresCert = ['hysteria2', 'tuic', 'anytls'].includes(protocol)
    || (tls === 1 && ['vmess', 'vless', 'trojan'].includes(protocol))
  if (requiresCert) {
    const certMode = String(node.tls_settings?.cert_mode || '').trim().toLowerCase()
    if (!['self', 'http', 'dns'].includes(certMode)) {
      return `${protocol} 通用直连模板的 tls_settings.cert_mode 必须是 self、http 或 dns。`
    }
  }
  return null
}

export default function CreateInstancePage() {
  const { user } = useAuth()
  const [form] = Form.useForm()
  const [creds, setCreds] = useState<CredentialItem[]>([])
  const [regions, setRegions] = useState<Region[]>([])
  const [bundles, setBundles] = useState<Bundle[]>([])
  const [blueprints, setBlueprints] = useState<Blueprint[]>([])
  const [panelNodes, setPanelNodes] = useState<PanelNode[]>([])
  const [sniEntries, setSniEntries] = useState<SniEntry[]>([])
  const [loadingMeta, setLoadingMeta] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [selectedPlatform, setSelectedPlatform] = useState<string | undefined>()
  const [dnsDomains, setDnsDomains] = useState<DnsmgrDomain[]>([])
  const [dnsDomainsStatus, setDnsDomainsStatus] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle')
  const [dnsDomainsError, setDnsDomainsError] = useState<string>()
  const [dnsRecords, setDnsRecords] = useState<Record<number, DnsmgrRecord[] | 'loading' | { error: string }>>({})
  const selectedTemplateId = Form.useWatch('node_template_id', form)
  const targetDomainId = Form.useWatch('target_domain_id', form)
  const targetSubdomain = Form.useWatch('target_subdomain', form)
  const selectedNodeBinding = Form.useWatch('node_binding', form)
  const autoDeployV2Node = Form.useWatch('auto_deploy_v2node', form)
  const navigate = useNavigate()

  const templateNodes = panelNodes.filter((node) => node.type === 'v2node' && (node.is_template || (
    Array.isArray(node.tags) && node.tags.includes('template') && !node.show
  )))
  const bindablePanelNodes = panelNodes.filter(
    (node) => !(node.type === 'v2node' && Array.isArray(node.tags) && node.tags.includes('template')),
  )
  const selectedTemplate = templateNodes.find((node) => node.id === Number(selectedTemplateId))
  const selectedBoundNode = bindablePanelNodes.find(
    (node) => `${node.type}:${node.id}` === selectedNodeBinding,
  )
  const selectedAutoDeployNode = selectedTemplate || selectedBoundNode
  const autoDeployReason = selectedTemplate
    ? templateBlockReason(selectedTemplate as Parameters<typeof templateBlockReason>[0])
    : autoDeployBlockReason(selectedAutoDeployNode)
  const autoDeployableSelection = Boolean(selectedAutoDeployNode && !autoDeployReason)
  const templateFields = templateLaunchFields(selectedTemplate as Parameters<typeof templateLaunchFields>[0])
  const unoccupiedSni = availableTemplateSni(sniEntries)
  const needsTargetDomain = Boolean(user?.is_admin && selectedTemplateId && templateFields.domain)
  const selectedDnsDomain = dnsDomains.find((domain) => domain.id === Number(targetDomainId))
  const targetHostname = selectedDnsDomain && !subdomainError(targetSubdomain, selectedDnsDomain.name)
    ? buildTargetHostname(targetSubdomain, selectedDnsDomain.name)
    : undefined
  const selectedDomainRecords = selectedDnsDomain ? dnsRecords[selectedDnsDomain.id] : undefined
  const conflictingRecords = targetHostname && selectedDnsDomain && Array.isArray(selectedDomainRecords)
    ? matchingARecords(selectedDnsDomain.name, selectedDomainRecords, targetHostname)
    : []
  const nginxCoverSelected = Boolean(
    selectedAutoDeployNode?.listen_ip === '127.0.0.1'
    && Number(selectedAutoDeployNode?.tls) === 1,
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
    void Promise.all([
      api.get<{ nodes: PanelNode[] }>('/integrations/xiaov2board/nodes'),
      api.get<SniEntry[]>('/sni'),
    ]).then(([nodeRes, sniRes]) => {
      setPanelNodes(nodeRes.data.nodes || [])
      setSniEntries(sniRes.data || [])
    }).catch(() => { setPanelNodes([]); setSniEntries([]) })
  }, [user?.is_admin])

  useEffect(() => {
    if (!needsTargetDomain || dnsDomainsStatus !== 'idle') return
    setDnsDomainsStatus('loading')
    void api.get<{ domains: DnsmgrDomain[] }>('/integrations/dnsmgr/domains')
      .then((res) => {
        setDnsDomains(res.data.domains || [])
        setDnsDomainsStatus('ready')
      })
      .catch((err) => {
        setDnsDomainsError(getErrorMessage(err))
        setDnsDomainsStatus('error')
      })
  }, [needsTargetDomain, dnsDomainsStatus])

  useEffect(() => {
    if (needsTargetDomain && dnsDomains.length === 1 && !form.getFieldValue('target_domain_id')) {
      form.setFieldValue('target_domain_id', dnsDomains[0].id)
    }
  }, [needsTargetDomain, dnsDomains, selectedTemplateId])

  useEffect(() => {
    const domainId = selectedDnsDomain?.id
    if (!needsTargetDomain || domainId === undefined || dnsRecords[domainId] !== undefined) return
    setDnsRecords((current) => ({ ...current, [domainId]: 'loading' }))
    void api.get<{ records: DnsmgrRecord[] }>(`/integrations/dnsmgr/domains/${domainId}/records`)
      .then((res) => setDnsRecords((current) => ({ ...current, [domainId]: res.data.records || [] })))
      .catch((err) => setDnsRecords((current) => ({ ...current, [domainId]: { error: getErrorMessage(err) } })))
  }, [needsTargetDomain, selectedDnsDomain?.id, dnsRecords])

  useEffect(() => {
    // The domain rule reflects record loading; re-run it so a stale "loading" error clears.
    if (selectedDomainRecords !== 'loading' && form.isFieldTouched('target_domain_id')) {
      void form.validateFields(['target_domain_id']).catch(() => undefined)
    }
  }, [selectedDomainRecords])

  useEffect(() => {
    form.setFieldValue('confirm_dns_overwrite', false)
  }, [targetHostname])

  const resetTargetDomain = () => {
    form.setFieldsValue({ target_subdomain: undefined, target_domain_id: undefined, confirm_dns_overwrite: false })
  }

  const loadRegions = async (credentialId: number) => {
    try {
      const res = await api.get<Region[]>('/catalog/regions', {
        params: { credential_id: credentialId },
      })
      setRegions(res.data)
      setBundles([])
      setBlueprints([])
      form.setFieldsValue({ region: undefined, blueprint_id: undefined, bundle_id: undefined })
    } catch (err) {
      message.error(getErrorMessage(err))
    }
  }

  const loadCatalog = async (region: string, credentialId: number) => {
    setLoadingMeta(true)
    form.setFieldsValue({ blueprint_id: undefined, bundle_id: undefined, password: undefined, password_confirm: undefined })
    setSelectedPlatform(undefined)
    try {
      const [bRes, pRes] = await Promise.all([
        api.get<Bundle[]>('/catalog/bundles', { params: { region, credential_id: credentialId } }),
        api.get<Blueprint[]>('/catalog/blueprints', {
          params: { region, credential_id: credentialId },
        }),
      ])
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
      message.error(getErrorMessage(err))
    } finally {
      setLoadingMeta(false)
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
        subtitle="按顺序填写：服务器 → 登录与网络 → 节点联动 → 探测与自愈 → 开机脚本。"
      />
      <Card>
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            allocate_static_ip: true,
            open_all_ports: true,
            enable_network_tuning: false,
            startup_script_mode: 'once',
            monitor_enabled: false,
            monitor_port: 443,
            monitor_failure_threshold: 3,
            monitor_cooldown_minutes: 360,
            auto_change_ip: false,
            auto_deploy_v2node: false,
            takeover_bound_node: false,
          }}
          onFinish={async (values) => {
            setSubmitting(true)
            try {
              const {
                password_confirm: _confirm,
                node_binding: nodeBinding,
                node_template_id: nodeTemplateId,
                template_sni_id: templateSniId,
                target_subdomain: targetSubdomainValue,
                target_domain_id: targetDomainIdValue,
                confirm_dns_overwrite: confirmDnsOverwrite,
                ...payload
              } = values
              const targetDomain = dnsDomains.find((domain) => domain.id === Number(targetDomainIdValue))
              if (targetDomain && targetSubdomainValue) {
                payload.target_hostname = buildTargetHostname(targetSubdomainValue, targetDomain.name)
                if (confirmDnsOverwrite) payload.confirm_dns_overwrite = true
              }
              if (nodeBinding) {
                const [nodeType, nodeId] = String(nodeBinding).split(':')
                payload.xiaov2board_node_type = nodeType
                payload.xiaov2board_node_id = Number(nodeId)
              }
              if (nodeTemplateId) payload.xiaov2board_template_id = Number(nodeTemplateId)
              if (Array.isArray(payload.group_id)) payload.group_id = payload.group_id.map(Number)
              if (templateSniId) payload.xiaov2board_sni_id = Number(templateSniId)
              if (selectedPlatform) payload.platform = selectedPlatform
              // 未填写时不要传 password 字段，让后端走默认行为
              if (!payload.password) delete payload.password
              if (!payload.startup_script) delete payload.startup_script
              const res = await api.post('/instances', payload, { timeout: 300000 })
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

          <Form.Item
            name="instance_name"
            label="实例名称"
            rules={[
              { required: true, message: '请输入名称' },
              {
                pattern: /^[a-zA-Z0-9][a-zA-Z0-9-]*$/,
                message: '仅字母数字和连字符，且以字母或数字开头',
              },
            ]}
          >
            <Input placeholder="my-instance" />
          </Form.Item>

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
                if (bp?.platform?.toUpperCase().includes('WIN')) {
                  form.setFieldValue('auto_deploy_v2node', false)
                  form.setFieldValue('enable_network_tuning', false)
                }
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
              placeholder="留空则自动生成强密码，创建后可在实例详情页查看"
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

          <Form.Item
            name="enable_network_tuning"
            label="网络优化（BBR + TCP 调优）"
            valuePropName="checked"
            extra="启用 BBR 拥塞控制并放宽文件描述符与 TCP 缓冲区上限，仅 Linux 实例生效"
          >
            <Switch disabled={Boolean(selectedPlatform?.toUpperCase().includes('WIN'))} />
          </Form.Item>

          <Divider orientation="left">3. 节点联动</Divider>
          {user?.is_admin ? (
            <Form.Item
              name="node_binding"
              label="创建后绑定现有 XiaoV2board 节点"
              extra="一台 Lightsail 实例只能绑定一个节点。创建成功后会把节点 Host 同步为新静态 IP。"
            >
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder={bindablePanelNodes.length ? '可选：选择一个现有节点' : '请先到“面板联动”配置并测试连接'}
                options={bindablePanelNodes.map((node) => ({
                  value: `${node.type}:${node.id}`,
                  label: `${Number(node.available_status || 0) > 0 ? '在线' : '离线'} · ${node.name || '节点'} · ${node.type}#${node.id} · ${node.host || '-'}${node.bound_instance ? ` · 已绑定 ${node.bound_instance.region}/${node.bound_instance.name}` : ''}`,
                }))}
                onChange={(value) => {
                  form.setFieldValue('takeover_bound_node', false)
                  resetTargetDomain()
                  if (value) {
                    form.setFieldValue('node_template_id', undefined)
                    const node = bindablePanelNodes.find(
                      (item) => `${item.type}:${item.id}` === value,
                    )
                    if (autoDeployBlockReason(node)) {
                      form.setFieldValue('auto_deploy_v2node', false)
                    }
                  } else if (!form.getFieldValue('node_template_id')) {
                    form.setFieldValue('auto_deploy_v2node', false)
                  }
                }}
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
          {user?.is_admin ? (
            <Form.Item
              name="node_template_id"
              label="从 v2node 模板创建并绑定"
              extra="可选。模板由“节点管理 → 保存为模板”创建；配置体检有错误的模板不能用于开机部署。"
            >
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder={templateNodes.length ? '可选：选择一个节点模板' : '暂无模板，请先到“节点管理”手工创建'}
                options={templateOptions(templateNodes as Parameters<typeof templateOptions>[0])}
                onChange={(value) => {
                  if (value) {
                    form.setFieldValue('node_binding', undefined)
                    form.setFieldValue('takeover_bound_node', false)
                  }
                  resetTargetDomain()
                  form.setFieldValue('template_sni_id', undefined)
                  const template = templateNodes.find((node) => node.id === Number(value))
                  if (template && templateBlockReason(template as Parameters<typeof templateBlockReason>[0])) {
                    form.setFieldValue('auto_deploy_v2node', false)
                  }
                  form.setFieldValue('group_id', template?.group_id?.map(String) || [])
                }}
              />
            </Form.Item>
          ) : null}
          {user?.is_admin && selectedTemplate ? (
            <Alert
              type={templateFields.sni || templateFields.domain ? 'warning' : 'success'}
              showIcon
              style={{ marginBottom: 24 }}
              message={`开通要求：${templateRequirementText(selectedTemplate as Parameters<typeof templateRequirementText>[0])}`}
            />
          ) : null}
          {user?.is_admin && selectedTemplateId ? (
            <Form.Item
              name="group_id"
              label="用户组 ID"
              extra="默认带入模板里保存的用户组 ID，开通前请确认这台实例真的要开放给这些用户组。"
              rules={[{ required: true, message: '至少填写一个用户组 ID' }]}
            >
              <Select mode="tags" tokenSeparators={[',']} />
            </Form.Item>
          ) : null}
          {user?.is_admin ? (
            <Form.Item
              name="auto_deploy_v2node"
              label="自动部署 v2node"
              valuePropName="checked"
              dependencies={["node_template_id", "node_binding"]}
              extra={
                autoDeployableSelection
                  ? nginxCoverSelected
                    ? selectedBoundNode
                      ? 'Nginx 掩护档迁移：沿用现有节点域名，更新 dnsmgr A 记录，再由开机脚本等待证书并配置本机 Nginx。'
                      : 'Nginx 掩护档：预建域名节点，更新 dnsmgr A 记录，再由开机脚本等待证书并配置本机 Nginx。'
                    : selectedTemplate
                      ? `按模板部署 ${selectedTemplate.protocol || 'v2node'}，复用模板的监听端口、传输与证书模式。`
                      : '复用现有节点 ID 与协议配置，在新实例上启动 v2node agent。'
                  : autoDeployReason
              }
              rules={[
                () => ({
                  validator: async (_, enabled) => {
                    if (enabled && !autoDeployableSelection) {
                      throw new Error(autoDeployReason || '当前节点不支持自动部署')
                    }
                  },
                }),
              ]}
            >
              <Switch
                disabled={
                  !autoDeployableSelection
                  || Boolean(selectedPlatform?.toUpperCase().includes('WIN'))
                }
                onChange={(enabled) => {
                  if (!enabled) resetTargetDomain()
                }}
              />
            </Form.Item>
          ) : null}
          {needsTargetDomain ? (
            <>
              <Form.Item
                label="实例域名"
                required
                extra={targetHostname
                  ? `完整域名：${targetHostname}`
                  : 'cert_mode=http/dns 的模板需要每台实例独享的域名：主域名从 dnsmgr 选择，子域名自定义；创建后自动指向新公网 IP。'}
              >
                <Space.Compact style={{ width: '100%' }}>
                  <Form.Item
                    name="target_subdomain"
                    noStyle
                    dependencies={['target_domain_id']}
                    rules={[{
                      validator: async (_, value) => {
                        const problem = subdomainError(value, selectedDnsDomain?.name)
                        if (problem) throw new Error(problem)
                      },
                    }]}
                  >
                    <Input placeholder="子域名，例如 hk1" autoComplete="off" style={{ width: '45%' }} />
                  </Form.Item>
                  <Form.Item
                    name="target_domain_id"
                    noStyle
                    rules={[{
                      validator: async (_, value) => {
                        if (!value) throw new Error('请选择主域名')
                        const records = dnsRecords[Number(value)]
                        if (records === undefined || records === 'loading') throw new Error('正在读取主域名解析记录，请稍后再提交')
                        if (!Array.isArray(records)) throw new Error(`读取解析记录失败，无法确认子域名是否已被使用：${records.error}`)
                      },
                    }]}
                  >
                    <Select
                      showSearch
                      optionFilterProp="label"
                      loading={dnsDomainsStatus === 'loading'}
                      placeholder={dnsDomainsStatus === 'error' ? 'dnsmgr 主域名读取失败' : '选择主域名'}
                      style={{ width: '55%' }}
                      options={dnsDomains.map((domain) => ({ value: domain.id, label: `.${domain.name}` }))}
                    />
                  </Form.Item>
                </Space.Compact>
              </Form.Item>
              {dnsDomainsStatus === 'error' ? (
                <Alert
                  type="error"
                  showIcon
                  style={{ marginBottom: 24 }}
                  message="dnsmgr 未配置或读取失败，无法为该模板签发证书"
                  description={dnsDomainsError}
                />
              ) : null}
              {selectedDomainRecords && !Array.isArray(selectedDomainRecords) && selectedDomainRecords !== 'loading' ? (
                <Alert
                  type="error"
                  showIcon
                  style={{ marginBottom: 24 }}
                  message="读取主域名解析记录失败，无法确认子域名是否已被使用"
                  description={selectedDomainRecords.error}
                />
              ) : null}
              {conflictingRecords.length ? (
                <>
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginBottom: 12 }}
                    message={`该子域名已有 A 记录指向 ${conflictingRecords.map(recordValueText).join('、')}，创建后将改指向新实例`}
                  />
                  <Form.Item
                    name="confirm_dns_overwrite"
                    valuePropName="checked"
                    preserve={false}
                    rules={[{
                      validator: async (_, checked) => {
                        if (!checked) throw new Error('请勾选确认后再创建，或换一个子域名')
                      },
                    }]}
                  >
                    <Checkbox>确认把 {targetHostname} 改指向新实例</Checkbox>
                  </Form.Item>
                </>
              ) : null}
            </>
          ) : null}
          {user?.is_admin && selectedTemplateId && templateFields.sni ? (
            <Form.Item
              name="template_sni_id"
              label="REALITY SNI"
              extra="只显示 SNI 库中合格且尚未被节点占用的条目；选中后同时填充 dest 与 server_name，并建立绑定。"
              rules={templateSniRules}
            >
              <Select
                showSearch
                filterOption={filterSniOption}
                placeholder={unoccupiedSni.length ? '选择合格且未占用的 SNI，可按备注或域名搜索' : '暂无合格且未占用的 SNI'}
                options={unoccupiedSni.map(sniEntryOption)}
              />
            </Form.Item>
          ) : null}
          {user?.is_admin && selectedTemplateId && templateFixedSniWarning(selectedTemplate as Parameters<typeof templateFixedSniWarning>[0]) ? (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 24 }}
              message={templateFixedSniWarning(selectedTemplate as Parameters<typeof templateFixedSniWarning>[0])}
            />
          ) : null}
          {selectedTemplateId ? (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 24 }}
              message={autoDeployV2Node ? '先从模板创建节点并注入无人值守部署脚本' : '实例成功后再从模板创建节点'}
              description={
                autoDeployV2Node
                  ? nginxCoverSelected
                    ? '实例启动后先安装 v2node、等待 DNS 与面板证书，再让 Nginx 仅绑定真实网卡的 443；回环 127.0.0.1:443 始终留给 v2node。'
                    : `实例启动后安装 v2node，并按模板中的 ${selectedTemplate?.protocol || '协议'}、端口和证书模式执行健康检查。`
                  : '节点失败只会显示警告，不会回滚或删除已经创建的 AWS 实例；面板生成的 Reality/后量子密钥不会由本系统读取或保存。'
              }
            />
          ) : null}
          <Divider orientation="left">4. 探测与自愈</Divider>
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
          <Form.Item
            name="auto_change_ip"
            label="判定入口被封后自动恢复"
            valuePropName="checked"
            extra="TCP 连续失败但面板心跳仍在线时触发；有入口池先切健康入口，池耗尽才换 AWS 静态 IP。两路都失败只告警。"
            dependencies={["monitor_enabled", "node_binding", "node_template_id", "allocate_static_ip"]}
            rules={[
              ({ getFieldValue }) => ({
                validator: async (_, enabled) => {
                  if (!enabled) return
                  if (!getFieldValue('monitor_enabled')) throw new Error('请先开启 TCP 定时探测')
                  if (!getFieldValue('node_binding') && !getFieldValue('node_template_id')) {
                    throw new Error('请先选择现有面板节点或节点模板')
                  }
                  if (!getFieldValue('allocate_static_ip')) throw new Error('请开启静态 IP')
                },
              }),
            ]}
          >
            <Switch />
          </Form.Item>

          <Divider orientation="left">5. 开机脚本</Divider>
          <Form.Item
            name="startup_script_mode"
            label="自定义开机脚本运行方式"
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

          <Form.Item
            name="startup_script"
            label="开机脚本"
            extra="通过 AWS Lightsail user data 注入且不保存到平台数据库。请勿在脚本中填写长期密钥。最大 14KB。"
          >
            <Input.TextArea
              rows={10}
              maxLength={14000}
              showCount
              placeholder={'#!/bin/bash\napt-get update -y\n# 在这里填写初始化命令'}
            />
          </Form.Item>

          <Button type="primary" htmlType="submit" loading={submitting} block>
            创建
          </Button>
        </Form>
      </Card>
    </PageContainer>
  )
}
