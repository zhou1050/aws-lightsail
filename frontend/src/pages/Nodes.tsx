import {
  Alert, Button, Card, Checkbox, Col, Collapse, Form, Input, InputNumber, Modal, Popconfirm,
  Radio, Row, Segmented, Select, Space, Spin, Switch, Table, Tabs, Tag, Typography, message,
} from 'antd'
import PageHeader, { PageContainer } from '../components/PageHeader'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import api, {
  DnsmgrDomain, DnsmgrRecord, NodeFormCapabilityCatalog, NodeFormFieldDefinition, NodeFormMode, NodeFormSection,
  SniEntry, V2Node, V2NodeBatchDeleteResult, V2NodeConfigHealth, getErrorMessage,
} from '../api/client'
import {
  fieldState, fixedJsonValues, generateObfsPassword, generateShortId, parseJsonObject, readJsonPath,
  resolveNodeFormCapabilities, tabForValidationPath, updateJsonPath, validationPathsFromError,
  withBackfilledObfsPassword,
} from '../utils/nodeFormCapabilities'
import {
  NODE_JSON_FIELDS, SERVER_PORT_LOCKED_HINT, buildNodePayload, inapplicableNodeFieldResets,
  isServerPortLocked, mergeNodeFormValues,
  normalizeClientPort,
} from '../utils/nodePayload'
import { nodePresets } from '../utils/nodePresets'
import { sniGuidance } from '../utils/sniGuidance'
import { fillSni, filterSniOption, saveNodeWithSni, sniOptions } from '../utils/nodeSni'
import { templateSniColumnText } from '../utils/nodeTemplates'
import {
  buildTargetHostname, matchingARecords, recordValueText, splitManagedHostname, subdomainError,
} from '../utils/instanceDomain'

type BoundInstanceIp = { bound: boolean; public_ip?: string | null; region?: string; name?: string; error?: string }

type JsonField = (typeof NODE_JSON_FIELDS)[number]
type NodeFormValues = Partial<Omit<V2Node, JsonField | 'group_id'>> & {
  group_id?: Array<number | string>
  tls_settings?: string
  network_settings?: string
  encryption_settings?: string
  padding_scheme?: string
}

const labels: Record<string, string> = {
  group_id: '用户组 ID', name: '节点名称', host: '客户端 Host', port: '客户端端口 port',
  server_port: '后端端口 server_port', protocol: '协议', rate: '倍率 rate', tls: 'TLS',
  cert_mode: '证书模式', allow_insecure: '允许不安全证书', server_name: 'Server Name', dest: 'Dest',
  provider: 'DNS Provider', dns_env: 'DNS 凭证环境变量', network: '传输方式',
  transport_path: '路径', transport_host: 'Host', transport_service_name: 'Service Name', transport_mode: 'XHTTP Mode',
  flow: 'Flow', encryption: 'Encryption', cipher: 'Cipher', udp_relay_mode: 'UDP Relay Mode',
  congestion_control: '拥塞控制', up_mbps: '上行 Mbps', down_mbps: '下行 Mbps',
  obfs: 'Obfs', obfs_password: 'Obfs Password', padding_scheme: 'Padding Scheme',
  disable_sni: '禁用 SNI', zero_rtt_handshake: '0-RTT', listen_ip: '监听 IP', route_id: '路由 ID',
  trusted_x_forwarded_for: '可信 X-Forwarded-For', parent_id: '父节点 ID', sort: '排序', tags: '标签', show: '订阅中显示',
  short_id: 'Short ID', fingerprint: 'TLS 指纹',
}

function jsonText(value: unknown): string {
  if (value == null) return ''
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function HealthReport({ health }: { health?: V2NodeConfigHealth | null }) {
  if (!health || health.ok) return <Alert type="success" showIcon message="配置体检通过" description="未发现与 v2node 协议定义冲突的字段。" />
  return <Space direction="vertical" style={{ width: '100%' }}>{health.issues.map((issue, index) =>
    <Alert key={`${issue.code}:${issue.field}:${index}`} type={issue.severity === 'error' ? 'error' : 'warning'} showIcon
      message={`${issue.field}：${issue.message}`} description={`修改建议：${issue.fix}`} />)}</Space>
}

export default function NodesPage() {
  const [form] = Form.useForm<NodeFormValues>()
  const [catalog, setCatalog] = useState<NodeFormCapabilityCatalog | null>(null)
  const [mode, setMode] = useState<NodeFormMode>('node')
  const [activeSection, setActiveSection] = useState<NodeFormSection>('basic')
  const [nodes, setNodes] = useState<V2Node[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [acting, setActing] = useState<string | null>(null)
  const [editing, setEditing] = useState<V2Node | null>(null)
  const [modalOpen, setModalOpen] = useState(false)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchResult, setBatchResult] = useState<V2NodeBatchDeleteResult | null>(null)
  const [selectedPresetKey, setSelectedPresetKey] = useState<string>()
  const [healthNode, setHealthNode] = useState<V2Node | null>(null)
  const [sniEntries, setSniEntries] = useState<SniEntry[]>([])
  const [sniLoading, setSniLoading] = useState(false)
  const [selectedSniId, setSelectedSniId] = useState<number>()
  const [manualSni, setManualSni] = useState(false)
  const [creationUnresolved, setCreationUnresolved] = useState(false)
  const [dnsDomains, setDnsDomains] = useState<DnsmgrDomain[]>([])
  const [dnsStatus, setDnsStatus] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle')
  const [dnsError, setDnsError] = useState<string>()
  const [dnsRecords, setDnsRecords] = useState<Record<number, DnsmgrRecord[] | 'loading' | { error: string }>>({})
  const [hostDomainId, setHostDomainId] = useState<number>()
  const [hostSubdomain, setHostSubdomain] = useState('')
  const [dnsTarget, setDnsTarget] = useState<'instance' | 'manual' | 'none'>('none')
  const [manualDnsIp, setManualDnsIp] = useState('')
  const [boundIp, setBoundIp] = useState<BoundInstanceIp & { loading?: boolean }>({ bound: false })
  const [confirmDnsOverwrite, setConfirmDnsOverwrite] = useState(false)
  const hostPickerInitialized = useRef(false)
  const selectedProtocol = Form.useWatch('protocol', form)
  const selectedTls = Form.useWatch('tls', form)
  const selectedNetwork = Form.useWatch('network', form)
  const selectedObfs = Form.useWatch('obfs', { form, preserve: true })
  const selectedListenIp = Form.useWatch('listen_ip', form)
  const tlsText = Form.useWatch('tls_settings', { form, preserve: true })
  Form.useWatch([], form)

  let tlsValues: Record<string, unknown> = {}
  try { tlsValues = parseJsonObject(tlsText, 'tls_settings') } catch { /* JSON editor owns the error. */ }
  const certMode = String(tlsValues.cert_mode || '')
  const capabilities = useMemo(() => catalog ? resolveNodeFormCapabilities(catalog, {
    protocol: selectedProtocol, tls: Number(selectedTls), network: selectedNetwork || undefined,
    certMode, mode, values: { obfs: selectedObfs, listen_ip: selectedListenIp },
  }) : null, [catalog, selectedProtocol, selectedTls, selectedNetwork, certMode, mode, selectedObfs, selectedListenIp])
  const protocolCapability = catalog && selectedProtocol ? catalog.protocols[selectedProtocol] : undefined
  const realitySni = Number(selectedTls) === 2 && Boolean(protocolCapability?.reality_sni_library)
  // Real certificates (HTTP-01/DNS-01) need a hostname; nodes pick it from dnsmgr instead of typing it.
  const needsDomainHost = mode === 'node' && Number(selectedTls) === 1 && ['http', 'dns'].includes(certMode)
  const selectedHostDomain = dnsDomains.find((domain) => domain.id === hostDomainId)
  const hostSubdomainProblem = subdomainError(hostSubdomain, selectedHostDomain?.name)
  const pickedHostname = selectedHostDomain && !hostSubdomainProblem
    ? buildTargetHostname(hostSubdomain, selectedHostDomain.name)
    : undefined
  const dnsTargetIp = dnsTarget === 'instance' ? boundIp.public_ip || undefined
    : dnsTarget === 'manual' ? manualDnsIp.trim() || undefined : undefined
  const hostRecords = selectedHostDomain ? dnsRecords[selectedHostDomain.id] : undefined
  const conflictingHostRecords = pickedHostname && selectedHostDomain && Array.isArray(hostRecords)
    ? matchingARecords(selectedHostDomain.name, hostRecords, pickedHostname)
      .filter((record) => recordValueText(record).trim() !== dnsTargetIp)
    : []
  const currentHost = String(form.getFieldValue('host') || '')
  const hostUnmanaged = needsDomainHost && dnsStatus === 'ready' && !hostDomainId && Boolean(currentHost) &&
    !splitManagedHostname(currentHost, dnsDomains)

  useEffect(() => {
    if (!needsDomainHost || dnsStatus !== 'idle') return
    setDnsStatus('loading')
    void api.get<{ domains: DnsmgrDomain[] }>('/integrations/dnsmgr/domains')
      .then((res) => { setDnsDomains(res.data.domains || []); setDnsStatus('ready') })
      .catch((err) => { setDnsError(getErrorMessage(err)); setDnsStatus('error') })
  }, [needsDomainHost, dnsStatus])

  useEffect(() => {
    if (!needsDomainHost || dnsStatus !== 'ready' || hostPickerInitialized.current) return
    hostPickerInitialized.current = true
    const split = splitManagedHostname(form.getFieldValue('host'), dnsDomains)
    if (split) { setHostDomainId(split.domainId); setHostSubdomain(split.subdomain) }
  }, [needsDomainHost, dnsStatus, dnsDomains, modalOpen])

  useEffect(() => {
    const domainId = selectedHostDomain?.id
    if (!needsDomainHost || domainId === undefined || dnsRecords[domainId] !== undefined) return
    setDnsRecords((current) => ({ ...current, [domainId]: 'loading' }))
    void api.get<{ records: DnsmgrRecord[] }>(`/integrations/dnsmgr/domains/${domainId}/records`)
      .then((res) => setDnsRecords((current) => ({ ...current, [domainId]: res.data.records || [] })))
      .catch((err) => setDnsRecords((current) => ({ ...current, [domainId]: { error: getErrorMessage(err) } })))
  }, [needsDomainHost, selectedHostDomain?.id, dnsRecords])

  useEffect(() => { setConfirmDnsOverwrite(false) }, [pickedHostname, dnsTargetIp])

  const loadSni = async (node?: V2Node) => {
    setSniLoading(true)
    try {
      const res = await api.get<SniEntry[]>('/sni')
      setSniEntries(res.data)
      if (node) {
        const bound = res.data.find((entry) => entry.qualified && entry.bound_node_type === 'v2node' &&
          entry.bound_node_id === node.id && node.tls_settings?.dest === entry.domain && node.tls_settings?.server_name === entry.domain)
        setSelectedSniId(bound?.id)
      }
    } catch (err) { message.error(getErrorMessage(err, '读取 SNI 库失败')) }
    finally { setSniLoading(false) }
  }

  const load = async () => {
    setLoading(true)
    try {
      const [nodeRes, catalogRes] = await Promise.all([
        api.get<{ nodes: V2Node[] }>('/integrations/xiaov2board/nodes'),
        api.get<NodeFormCapabilityCatalog>('/integrations/xiaov2board/v2node-form-capabilities'),
      ])
      setNodes((nodeRes.data.nodes || []).filter((node) => node.type === 'v2node'))
      setCatalog(catalogRes.data)
    } catch (err) { message.error(getErrorMessage(err, '读取 v2node 节点失败')) }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [])

  const setJsonValue = (definition: NodeFormFieldDefinition | undefined, value: unknown) => {
    if (!definition?.json_field || !definition.json_path) return
    try {
      form.setFieldValue(definition.json_field, updateJsonPath(
        form.getFieldValue(definition.json_field), definition.json_field, definition.json_path, value,
      ))
    } catch { message.error(`请先修正 ${definition.json_field} JSON`) }
  }
  const getJsonValue = (definition?: NodeFormFieldDefinition) => {
    if (!definition?.json_field || !definition.json_path) return undefined
    try { return readJsonPath(form.getFieldValue(definition.json_field), definition.json_field, definition.json_path) }
    catch { return undefined }
  }

  const applyProtocol = (protocol: string) => {
    if (!catalog) return
    const rule = catalog.protocols[protocol as keyof typeof catalog.protocols]
    if (!rule) return
    const oldTls = Number(form.getFieldValue('tls'))
    const tls = rule.tls_modes.includes(oldTls) ? oldTls : rule.tls_modes[0]
    const oldNetwork = form.getFieldValue('network')
    const network = rule.networks.includes(oldNetwork as never) ? oldNetwork : rule.networks[0]
    const nextForm = resolveNodeFormCapabilities(catalog, {
      protocol, tls, network: network || undefined, mode,
      certMode: tls === 1 ? 'self' : '', values: { listen_ip: rule.fixed_listen_ip || form.getFieldValue('listen_ip') },
    })
    form.setFieldsValue({
      ...inapplicableNodeFieldResets(catalog, nextForm),
      protocol: protocol as NodeFormValues['protocol'], tls: tls as NodeFormValues['tls'], network,
    })
    if (!rule.networks.length) form.setFieldsValue({ network: undefined, network_settings: '' })
    if (rule.fixed_listen_ip) form.setFieldValue('listen_ip', rule.fixed_listen_ip)
    if (tls === 1) form.setFieldValue('tls_settings', JSON.stringify({ cert_mode: 'self', allow_insecure: '1' }, null, 2))
  }

  const resetDnsHostPicker = () => {
    hostPickerInitialized.current = false
    setHostDomainId(undefined); setHostSubdomain(''); setDnsTarget('none'); setManualDnsIp('')
    setConfirmDnsOverwrite(false); setBoundIp({ bound: false })
  }

  const loadBoundInstanceIp = async (node: V2Node) => {
    setBoundIp({ bound: false, loading: true })
    try {
      const res = await api.get<BoundInstanceIp>(`/integrations/xiaov2board/v2nodes/${node.id}/instance-ip`)
      setBoundIp(res.data)
      if (res.data.public_ip) setDnsTarget('instance')
    } catch (err) {
      setBoundIp({ bound: false, error: getErrorMessage(err) })
    }
  }

  const pickHost = (domainId: number | undefined, subdomain: string) => {
    setHostDomainId(domainId); setHostSubdomain(subdomain)
    const domain = dnsDomains.find((item) => item.id === domainId)
    if (!domain || subdomainError(subdomain, domain.name)) return
    const hostname = buildTargetHostname(subdomain, domain.name)
    form.setFieldValue('host', hostname)
    // HTTP-01/DNS-01 certificates are issued for server_name, so keep it equal to the client host.
    setJsonValue(capabilities?.fields.server_name, hostname)
  }

  const openCreate = () => {
    if (!catalog) return message.warning('字段能力目录尚未加载，请稍后重试')
    resetDnsHostPicker()
    setSelectedSniId(undefined); setManualSni(false); setCreationUnresolved(false)
    setEditing(null); setSelectedPresetKey(undefined); setMode('node'); setActiveSection('basic')
    form.resetFields()
    const protocol = catalog.default_protocol
    const rule = catalog.protocols[protocol]
    form.setFieldsValue({ group_id: [1], port: 443, server_port: 443, protocol,
      tls: rule.tls_modes[0] as NodeFormValues['tls'], network: rule.networks[0], disable_sni: 0,
      zero_rtt_handshake: 0, rate: 1, show: 1, sort: 0, listen_ip: '0.0.0.0' })
    void loadSni(); setModalOpen(true)
  }

  const openEdit = (node: V2Node) => {
    resetDnsHostPicker()
    void loadBoundInstanceIp(node)
    setSelectedSniId(undefined); setManualSni(false); setCreationUnresolved(false)
    setEditing(node); setSelectedPresetKey(undefined); setMode('node'); setActiveSection('basic')
    form.resetFields()
    form.setFieldsValue({ ...node, trusted_x_forwarded_for: node.trusted_x_forwarded_for || undefined,
      tags: node.tags || undefined, disable_sni: node.disable_sni ? 1 : 0,
      zero_rtt_handshake: node.zero_rtt_handshake ? 1 : 0, show: node.show ?? (node.enabled ? 1 : 0),
      tls_settings: jsonText(node.tls_settings), network_settings: jsonText(node.network_settings),
      encryption_settings: jsonText(node.encryption_settings), padding_scheme: jsonText(node.padding_scheme) })
    void loadSni(node); setModalOpen(true)
  }

  const openCreateTemplate = () => {
    openCreate()
    setMode('template')
  }

  const openTemplate = (node: V2Node) => {
    openEdit(node)
    setMode('template')
  }

  const applyPreset = (key?: string) => {
    setSelectedSniId(undefined); setSelectedPresetKey(key)
    const preset = nodePresets.find((item) => item.key === key)
    if (preset) form.setFieldsValue(withBackfilledObfsPassword(preset.fields))
  }
  const selectedPreset = nodePresets.find((preset) => preset.key === selectedPresetKey)

  const chooseSni = (id?: number) => {
    setSelectedSniId(id)
    const entry = sniEntries.find((item) => item.id === id)
    if (!entry) return
    try {
      const tls = parseJsonObject(form.getFieldValue('tls_settings'), 'tls_settings')
      form.setFieldValue('tls_settings', JSON.stringify(fillSni(tls, entry), null, 2))
    } catch { setSelectedSniId(undefined); message.error('请先修正 TLS Settings JSON，再选择 SNI') }
  }

  const applyFixedDefaults = () => {
    if (!capabilities) return
    for (const [field, definition] of Object.entries(capabilities.fields)) {
      if (definition.state === 'fixed' && definition.value !== undefined && !definition.json_field && form.getFieldValue(field) !== definition.value) form.setFieldValue(field, definition.value)
    }
    for (const item of fixedJsonValues(capabilities)) {
      const raw = form.getFieldValue(item.field)
      const next = updateJsonPath(raw, item.field, item.path, item.value)
      if (raw !== next) form.setFieldValue(item.field, next)
    }
    for (const [field, definition] of Object.entries(capabilities.fields)) {
      if (!definition.must_include) continue
      const current = definition.json_field ? getJsonValue(definition) : form.getFieldValue(field)
      const values = Array.isArray(current) ? current.map(String) : []
      if (!values.includes(definition.must_include)) {
        if (definition.json_field) setJsonValue(definition, [...values, definition.must_include])
        else form.setFieldValue(field, [...values, definition.must_include])
      }
    }
  }
  useEffect(() => { applyFixedDefaults() }, [capabilities])

  const buildPayload = (values: NodeFormValues) => {
    if (!catalog || !capabilities) throw new Error('字段能力目录尚未加载')
    applyFixedDefaults()
    const current = form.getFieldsValue(true)
    return buildNodePayload({
      ...mergeNodeFormValues(
        selectedPreset?.fields,
        values as Record<string, unknown>,
        current,
      ),
      group_id: (current.group_id || values.group_id || []).map(Number),
    }, catalog, capabilities, mode)
  }

  const save = async (values: NodeFormValues) => {
    if (creationUnresolved || !catalog || !capabilities) return
    setSaving(true)
    try {
      applyFixedDefaults()
      for (const [field, definition] of Object.entries(capabilities.fields)) {
        const value = definition.json_field ? getJsonValue(definition) : form.getFieldValue(field)
        if (definition.state === 'required' && (value === undefined || value === null || value === '' || (Array.isArray(value) && !value.length))) {
          setActiveSection(definition.section); throw new Error(`请填写${labels[field] || field}`)
        }
        if (definition.must_include && (!Array.isArray(value) || !value.map(String).includes(definition.must_include))) {
          setActiveSection(definition.section); throw new Error(`${labels[field] || field} 必须包含 ${definition.must_include}`)
        }
      }
      const payload = buildPayload(values)
      if (mode === 'template') {
        if (editing?.is_template) await api.put(`/integrations/xiaov2board/v2node-templates/${editing.id}`, payload)
        else await api.post('/integrations/xiaov2board/v2node-templates', payload)
        message.success(editing?.is_template ? '节点模板已更新' : '节点模板已保存')
        setModalOpen(false); await load(); return
      }
      if (needsDomainHost) {
        if (!pickedHostname) {
          setActiveSection('security')
          throw new Error(hostSubdomainProblem && selectedHostDomain ? hostSubdomainProblem : '真实证书节点请在「安全与证书」里从 dnsmgr 选择证书域名')
        }
        payload.host = pickedHostname
        if (dnsTarget !== 'none') {
          if (!dnsTargetIp) {
            setActiveSection('security')
            throw new Error(dnsTarget === 'instance' ? '该节点没有可用的绑定实例 IP，请改为手填 IP 或不改解析' : '请填写 A 记录要指向的 IP')
          }
          if (conflictingHostRecords.length && !confirmDnsOverwrite) {
            setActiveSection('security')
            throw new Error('该域名已有 A 记录指向其它地址，请勾选确认后再保存')
          }
          // Point DNS first: v2node starts HTTP-01/DNS-01 issuance as soon as it pulls the saved node.
          await api.post('/integrations/dnsmgr/records/point', {
            fqdn: pickedHostname, ip: dnsTargetIp, confirm_overwrite: confirmDnsOverwrite,
          })
        }
      }
      const entry = mode === 'node' && realitySni && !manualSni ? sniEntries.find((item) => item.id === selectedSniId) : undefined
      if (mode === 'node' && realitySni && !manualSni && selectedSniId !== undefined && !entry) throw new Error('所选 SNI 已不在库中，请重新选择')
      await saveNodeWithSni(api, payload, editing?.id, entry, (node) => { setCreationUnresolved(node === null); if (node) setEditing(node) })
      message.success(entry ? 'v2node 已保存，SNI 库绑定已建立' : 'v2node 已保存')
      setModalOpen(false); await load()
    } catch (err) {
      const paths = validationPathsFromError(err)
      if (paths.length) setActiveSection(tabForValidationPath(catalog, capabilities, paths[0]))
      message.error(getErrorMessage(err, err instanceof Error ? err.message : '保存节点失败'))
    } finally { setSaving(false) }
  }

  const copyNode = async (node: V2Node) => {
    setActing(`copy:${node.id}`)
    try { await api.post(`/integrations/xiaov2board/v2nodes/${node.id}/copy`); message.success(`已复制 ${node.name}，副本默认停用`); await load() }
    catch (err) { message.error(getErrorMessage(err, '复制节点失败')) } finally { setActing(null) }
  }
  const deleteNode = async (node: V2Node) => {
    setActing(`delete:${node.id}`)
    try { await api.delete(`/integrations/xiaov2board/v2nodes/${node.id}`); message.success(`已删除 ${node.name}`); setSelectedIds((ids) => ids.filter((id) => id !== node.id)); await load() }
    catch (err) { message.error(getErrorMessage(err, '删除节点失败')) } finally { setActing(null) }
  }
  const batchDelete = async () => {
    if (!selectedIds.length) return
    setActing('batch-delete'); setBatchResult(null)
    try {
      const res = await api.post<V2NodeBatchDeleteResult>('/integrations/xiaov2board/v2nodes/batch-delete', { ids: selectedIds })
      setBatchResult(res.data); setSelectedIds(res.data.failed.map((item) => item.id))
      res.data.failed.length ? message.warning(res.data.message) : message.success(res.data.message)
      await load()
    } catch (err) { message.error(getErrorMessage(err, '批量删除请求失败')) } finally { setActing(null) }
  }

  const structuredField = (field: string) => {
    if (!capabilities) return null
    const definition = capabilities.fields[field]
    if (!definition) return null
    const required = definition.state === 'required'
    const fixed = definition.state === 'fixed'
    const label = <>{labels[field] || field}{required && <Typography.Text type="danger"> *</Typography.Text>}</>
    const value = definition.json_field ? getJsonValue(definition) : form.getFieldValue(field)
    const change = (next: unknown) => definition.json_field ? setJsonValue(definition, next) : form.setFieldValue(field, next)
    if (definition.must_include) return <Form.Item label={label} extra={`必须包含 ${definition.must_include}`}><Select mode="tags" value={Array.isArray(value) ? value.map(String) : []}
      onChange={change} /></Form.Item>
    if (field === 'allow_insecure') return <Form.Item label={label}><Input disabled value={String(definition.value ?? value ?? '')} /></Form.Item>
    if (field === 'cert_mode' || definition.options) return <Form.Item label={label} extra={field === 'fingerprint' ? '不选则由面板使用默认值（Chrome）' : undefined}><Select disabled={fixed} allowClear={!required} value={value}
      options={(definition.options || []).map((item) => ({ value: item, label: String(item) }))} onChange={(next) => {
        if (field === 'cert_mode') {
          const current = parseJsonObject(form.getFieldValue('tls_settings'), 'tls_settings')
          const cleaned: Record<string, unknown> = { cert_mode: next }
          if (next === 'self') cleaned.allow_insecure = '1'
          if (next === 'http' || next === 'dns') cleaned.server_name = current.server_name
          if (next === 'dns') { cleaned.provider = current.provider; cleaned.dns_env = current.dns_env }
          form.setFieldValue('tls_settings', JSON.stringify(cleaned, null, 2))
        } else {
          change(next)
        }
      }} /></Form.Item>
    if (['up_mbps', 'down_mbps'].includes(field)) return <Form.Item label={label}><InputNumber min={0} style={{ width: '100%' }} value={value as number} onChange={change} /></Form.Item>
    if (['disable_sni', 'zero_rtt_handshake'].includes(field)) return <Form.Item label={label}><Switch checked={Boolean(value)} onChange={change} /></Form.Item>
    if (field === 'obfs_password') return <Form.Item label={label}><Space.Compact style={{ width: '100%' }}><Input.Password value={String(value || '')} onChange={(e) => change(e.target.value)} /><Button onClick={() => change(generateObfsPassword())}>生成</Button></Space.Compact></Form.Item>
    if (field === 'short_id') return <Form.Item label={label}><Space.Compact style={{ width: '100%' }}><Input value={String(value || '')} onChange={(e) => change(e.target.value)} /><Button onClick={() => change(generateShortId())}>一键随机</Button></Space.Compact></Form.Item>
    return <Form.Item label={label}><Input disabled={fixed} value={String(value ?? '')} onChange={(event) => change(event.target.value)} /></Form.Item>
  }

  const serverPortLocked = isServerPortLocked(mode, editing)
  const basicSection = capabilities && <Row gutter={16}>
    <Col xs={24} md={8}><Form.Item name="group_id" label="用户组 ID" rules={[{ required: true, message: '至少填写一个用户组 ID' }]}><Select mode="tags" tokenSeparators={[',']} /></Form.Item></Col>
    <Col xs={24} md={8}><Form.Item name="name" label={mode === 'template' ? '模板名称' : '节点名称'} rules={[{ required: true }]}><Input placeholder={mode === 'template' ? '例如：HY2-真实证书-100M' : undefined} /></Form.Item></Col>
    <Col xs={24} md={8}><Form.Item name="host" label="客户端 Host" rules={mode === 'node' ? [{ required: true }] : []} extra={needsDomainHost ? '真实证书节点的 Host 在「2. 安全与证书」里从 dnsmgr 选择' : undefined}><Input disabled={mode === 'template'} readOnly={needsDomainHost} placeholder={mode === 'template' ? '系统自动写入 0.0.0.0' : undefined} /></Form.Item></Col>
    <Col xs={12} md={6}><Form.Item name="port" label="客户端端口 port" extra={protocolCapability?.allows_port_range ? '可填单端口或起-止范围（端口跳跃）；范围不需要包含后端端口，靠 UDP NAT 转发到后端端口' : '当前协议只允许单端口'} rules={[{ required: true }, { validator: (_, value) => {
      try { normalizeClientPort(value, Boolean(protocolCapability?.allows_port_range)); return Promise.resolve() }
      catch (error) { return Promise.reject(error) }
    } }]}><Input placeholder={protocolCapability?.allows_port_range ? '例如 52000-53000' : '例如 443'} /></Form.Item></Col>
    <Col xs={12} md={6}><Form.Item name="server_port" label="后端端口 server_port" rules={[{ required: true }]} extra={serverPortLocked ? SERVER_PORT_LOCKED_HINT : undefined}><InputNumber min={1} max={65535} disabled={serverPortLocked} style={{ width: '100%' }} /></Form.Item></Col>
    <Col xs={12} md={6}><Form.Item name="protocol" label="协议" rules={[{ required: true }]}><Select options={capabilities.protocolOptions.map((value) => ({ value, label: value }))} onChange={applyProtocol} /></Form.Item></Col>
    <Col xs={12} md={6}><Form.Item name="rate" label="倍率 rate" rules={[{ required: true }]}><InputNumber min={0} step={0.1} style={{ width: '100%' }} /></Form.Item></Col>
  </Row>

  const realityBlock = capabilities && realitySni && <Card size="small" title="REALITY 伪装目标">
    {mode === 'template' ? <Alert type="info" showIcon message="模板不固定 SNI" description="保存模板时会清空 dest、server_name 与 short_id；开通实例时从 SNI 库选择未占用的合格条目，short_id 由面板重新生成。" /> : <>
      <Space style={{ marginBottom: 12 }}><Switch checked={manualSni} onChange={(manual) => { setManualSni(manual); setSelectedSniId(undefined) }} /><span>手工输入</span><Button size="small" loading={sniLoading} onClick={() => void loadSni()}>刷新 SNI 库</Button></Space>
      {!manualSni ? <Form.Item label="SNI 库 *"><Select showSearch allowClear loading={sniLoading} value={selectedSniId} filterOption={filterSniOption} placeholder="选择合格 SNI，将同时填充 dest 与 server_name" options={sniOptions(sniEntries, nodes, editing?.id)} onChange={chooseSni} /></Form.Item>
        : <Row gutter={16}><Col span={12}>{structuredField('dest')}</Col><Col span={12}>{structuredField('server_name')}</Col></Row>}
      {(manualSni || !selectedSniId) && <Alert type="warning" showIcon message="手工填写的伪装目标未纳入 SNI 库，不受合格性校验与定期复检保护" />}
      <Collapse ghost size="small" items={[{ key: 'guide', label: '伪装目标怎么选？', children: <ul>{sniGuidance.map((item) => <li key={item}>{item}</li>)}</ul> }]} />
    </>}
    <Row gutter={16} style={{ marginTop: 12 }}>
      <Col span={12}>{structuredField('fingerprint')}</Col>
      {mode === 'node' && <Col span={12}>{structuredField('short_id')}</Col>}
    </Row>
  </Card>

  const securitySection = capabilities && <Space direction="vertical" style={{ width: '100%' }}><Row gutter={16}>
    <Col xs={24} md={8}><Form.Item name="tls" label="TLS" rules={[{ required: true }]}><Select disabled={fieldState(capabilities, 'tls') === 'fixed'} options={(capabilities.fields.tls?.options || []).map((value) => ({ value, label: String(value) }))} onChange={(value) => {
      const current = parseJsonObject(form.getFieldValue('tls_settings'), 'tls_settings')
      if (value === 0) form.setFieldValue('tls_settings', '')
      if (value === 1) form.setFieldValue('tls_settings', JSON.stringify({ cert_mode: 'self', allow_insecure: '1' }, null, 2))
      if (value === 2) form.setFieldValue('tls_settings', JSON.stringify({ dest: current.dest, server_name: current.server_name }, null, 2))
    }} /></Form.Item></Col>
    {!realitySni && Object.entries(capabilities.fields).filter(([field, def]) => def.section === 'security' && def.json_field && !(mode === 'template' && field === 'server_name')).map(([field]) => <Col xs={24} md={8} key={field}>{structuredField(field)}</Col>)}
  </Row>{needsDomainHost && <Card size="small" title="证书域名（dnsmgr）">
    {dnsStatus === 'error' && <Alert type="error" showIcon style={{ marginBottom: 12 }} message="dnsmgr 未配置或读取失败，无法选择证书域名" description={dnsError} />}
    {hostUnmanaged && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`当前 Host ${currentHost} 不在 dnsmgr 管理的主域名下`} description="请重新选择主域名和子域名；保存后客户端 Host 与 server_name 会改成新域名。" />}
    <Form.Item label="证书域名 *" extra={pickedHostname ? `完整域名：${pickedHostname}（同时写入客户端 Host 与 server_name）` : '主域名从 dnsmgr 选择，子域名自定义'} validateStatus={hostSubdomain && hostSubdomainProblem ? 'error' : undefined} help={hostSubdomain && selectedHostDomain ? hostSubdomainProblem || undefined : undefined}>
      <Space.Compact style={{ width: '100%' }}>
        <Input style={{ width: '45%' }} placeholder="子域名，例如 hk1" value={hostSubdomain} onChange={(event) => pickHost(hostDomainId, event.target.value)} />
        <Select style={{ width: '55%' }} showSearch optionFilterProp="label" loading={dnsStatus === 'loading'} placeholder="选择主域名" value={hostDomainId}
          options={dnsDomains.map((domain) => ({ value: domain.id, label: `.${domain.name}` }))} onChange={(value) => pickHost(value, hostSubdomain)} />
      </Space.Compact>
    </Form.Item>
    <Form.Item label="保存时 A 记录">
      <Radio.Group value={dnsTarget} onChange={(event) => setDnsTarget(event.target.value)}>
        <Space direction="vertical">
          <Radio value="instance" disabled={!boundIp.public_ip}>
            指向绑定实例 IP{boundIp.loading ? '（读取中…）' : boundIp.public_ip ? `：${boundIp.public_ip}（${boundIp.region}/${boundIp.name}）` : boundIp.error ? `（${boundIp.error}）` : '（该节点未绑定实例）'}
          </Radio>
          <Radio value="manual">手填 IP{dnsTarget === 'manual' && <Input size="small" style={{ width: 180, marginLeft: 8 }} placeholder="203.0.113.10" value={manualDnsIp} onChange={(event) => setManualDnsIp(event.target.value)} />}</Radio>
          <Radio value="none">不改解析（域名已经正确解析时选择）</Radio>
        </Space>
      </Radio.Group>
    </Form.Item>
    {dnsTarget !== 'none' && conflictingHostRecords.length > 0 && <>
      <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`该域名已有 A 记录指向 ${conflictingHostRecords.map(recordValueText).join('、')}，保存后将改指向 ${dnsTargetIp || '所选 IP'}`} />
      <Checkbox checked={confirmDnsOverwrite} onChange={(event) => setConfirmDnsOverwrite(event.target.checked)}>确认把 {pickedHostname} 改指向 {dnsTargetIp}</Checkbox>
    </>}
  </Card>}{Number(selectedTls) === 0 && <Alert type="info" showIcon message="此协议当前不使用 TLS 证书配置" />}{realityBlock}</Space>

  const transportSection = capabilities && <Row gutter={16}>
    <Col xs={24} md={8}><Form.Item name="network" label="传输方式" rules={[{ required: true }]}><Select disabled={fieldState(capabilities, 'network') === 'fixed'} options={(capabilities.fields.network?.options || []).map((value) => ({ value, label: String(value) }))} /></Form.Item></Col>
    {Object.entries(capabilities.fields).filter(([field, def]) => def.section === 'transport' && field !== 'network').map(([field]) => <Col xs={24} md={8} key={field}>{structuredField(field)}</Col>)}
  </Row>

  const protocolSection = capabilities && <Row gutter={16}>
    {Object.entries(capabilities.fields).filter(([field, def]) => def.section === 'protocol' && !['padding_scheme', 'encryption_settings'].includes(field)).map(([field]) => <Col xs={24} md={8} key={field}>{structuredField(field)}</Col>)}
    {(['encryption_settings', 'padding_scheme'] as const).filter((field) => capabilities.fields[field]).map((field) => <Col span={24} key={field}><Form.Item label={`${labels[field]}（结构化 JSON）`}><Input.TextArea value={form.getFieldValue(field)} onChange={(e) => form.setFieldValue(field, e.target.value)} /></Form.Item></Col>)}
  </Row>

  const advancedSection = capabilities && <Space direction="vertical" style={{ width: '100%' }}>
    <Collapse items={[{ key: 'advanced', label: '高级参数', children: <Row gutter={16}>{['listen_ip', 'trusted_x_forwarded_for', 'route_id', 'parent_id', 'sort', 'tags', 'show'].filter((field) => capabilities.fields[field]).map((field) => <Col xs={24} md={8} key={field}>
      {field === 'show' ? <Form.Item name={field} label={labels[field]} valuePropName="checked"><Switch /></Form.Item>
        : field === 'tags' ? <Form.Item name={field} label={labels[field]}><Select mode="tags" /></Form.Item>
        : field === 'trusted_x_forwarded_for' ? structuredField(field)
        : ['route_id', 'parent_id', 'sort'].includes(field) ? <Form.Item name={field} label={labels[field]}><InputNumber style={{ width: '100%' }} /></Form.Item>
        : <Form.Item name={field} label={labels[field]}><Input disabled={fieldState(capabilities, field) === 'fixed'} /></Form.Item>}
    </Col>)}</Row> }]} />
    <Collapse items={[{ key: 'json', label: 'JSON 逃生舱（与结构化表单双向同步）', children: <Row gutter={16}>{capabilities.jsonFields.map((field) => <Col span={24} key={field}><Form.Item name={field} label={`${field}（JSON）`} rules={[{ validator: (_, raw) => {
      if (!raw?.trim()) return Promise.resolve()
      try { JSON.parse(raw); return Promise.resolve() } catch { return Promise.reject(new Error('不是有效 JSON')) }
    } }]}><Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} /></Form.Item></Col>)}</Row> }]} />
  </Space>

  const sectionContent: Partial<Record<NodeFormSection, ReactNode>> = {
    basic: basicSection, security: securitySection, transport: transportSection, protocol: protocolSection, advanced: advancedSection,
  }
  const ordinaryNodes = nodes.filter((node) => !node.is_template)
  const templateNodes = nodes.filter((node) => node.is_template)

  return <PageContainer>
    <PageHeader
      title="节点管理"
      subtitle="仅管理统一表中的 v2node 节点与模板，不操作旧协议节点表。"
      extra={<><Button onClick={() => void load()} loading={loading}>刷新</Button><Button onClick={openCreateTemplate}>保存为模板</Button><Button type="primary" onClick={openCreate}>新增 v2node</Button></>}
    />
    {batchResult && <Alert closable onClose={() => setBatchResult(null)} type={batchResult.failed.length ? 'warning' : 'success'} showIcon message={batchResult.message} description={<Space direction="vertical" size={2}>{batchResult.succeeded.length > 0 && <span>成功：{batchResult.succeeded.map((id) => `#${id}`).join('、')}</span>}{batchResult.failed.map((item) => <span key={item.id}>失败：#{item.id} — {item.error}</span>)}</Space>} />}
    <Tabs items={[{
      key: 'nodes', label: `普通节点（${ordinaryNodes.length}）`, children: <Card><Space style={{ marginBottom: 16 }} wrap><Typography.Text>已选择 {selectedIds.length} 个节点</Typography.Text><Popconfirm title={`确认删除选中的 ${selectedIds.length} 个 v2node？`} disabled={!selectedIds.length} onConfirm={() => void batchDelete()}><Button danger disabled={!selectedIds.length} loading={acting === 'batch-delete'}>批量删除</Button></Popconfirm></Space>
      <Table<V2Node> rowKey="id" loading={loading} dataSource={ordinaryNodes} rowSelection={{ selectedRowKeys: selectedIds, onChange: (keys) => setSelectedIds(keys.map(Number)) }} pagination={{ pageSize: 20, showSizeChanger: true }} scroll={{ x: 1050 }} columns={[
        { title: '名称', dataIndex: 'name', fixed: 'left', width: 170 }, { title: '协议', dataIndex: 'protocol', width: 110 }, { title: '客户端地址', width: 220, render: (_, node) => `${node.host}:${node.port}` }, { title: '后端端口', dataIndex: 'server_port', width: 100 }, { title: 'TLS', dataIndex: 'tls', width: 70 }, { title: '传输', dataIndex: 'network', width: 100, render: (value) => value || '协议内置' },
        { title: '配置体检', width: 120, render: (_, node) => <Button type="link" size="small" onClick={() => setHealthNode(node)}><Tag color={node.config_health?.has_errors ? 'red' : node.config_health?.ok ? 'green' : 'orange'}>{node.config_health?.ok ? '通过' : `${node.config_health?.issues.length || 0} 项问题`}</Tag></Button> },
        { title: '状态', width: 90, render: (_, node) => <Tag color={Number(node.available_status || 0) > 0 ? 'green' : 'default'}>{Number(node.available_status || 0) > 0 ? '在线' : '离线'}</Tag> },
        { title: '操作', fixed: 'right', width: 190, render: (_, node) => <Space size="small"><Button type="link" size="small" onClick={() => openEdit(node)}>编辑</Button><Button type="link" size="small" loading={acting === `copy:${node.id}`} onClick={() => void copyNode(node)}>复制</Button><Popconfirm title={`确认删除 ${node.name}？`} onConfirm={() => void deleteNode(node)}><Button danger type="link" size="small" loading={acting === `delete:${node.id}`}>删除</Button></Popconfirm></Space> },
      ]} />
    </Card>,
    }, {
      key: 'templates', label: `节点模板（${templateNodes.length}）`, children: <Card>
        <Alert type="info" showIcon style={{ marginBottom: 16 }} message="模板是开机部署的配置蓝本" description="修改模板不会影响已经开出来的节点；新节点复制的是开通当时的模板配置。" />
        <Table<V2Node> rowKey="id" loading={loading} dataSource={templateNodes} pagination={{ pageSize: 20, showSizeChanger: true }} scroll={{ x: 900 }} columns={[
          { title: '模板', width: 180, render: (_, node) => `${node.name} (#${node.id})` },
          { title: '协议', dataIndex: 'protocol', width: 110 },
          { title: '证书模式', width: 110, render: (_, node) => node.template_requirements?.cert_mode || '不需要' },
          { title: '需要域名', width: 100, render: (_, node) => node.template_requirements?.needs_domain ? '是' : '否' },
          { title: '需要 REALITY SNI', width: 150, render: (_, node) => templateSniColumnText(node) },
          { title: '配置体检', width: 150, render: (_, node) => <Button type="link" size="small" onClick={() => setHealthNode(node)}><Tag color={node.config_health?.has_errors ? 'red' : node.config_health?.ok ? 'green' : 'orange'}>{node.config_health?.ok ? '通过' : node.config_health?.has_errors ? `不可用：${node.config_health.issues.filter((item) => item.severity === 'error').length} 项错误` : `${node.config_health?.issues.length || 0} 项提示`}</Tag></Button> },
          { title: '操作', fixed: 'right', width: 130, render: (_, node) => <Space size="small"><Button type="link" size="small" onClick={() => openTemplate(node)}>编辑</Button><Popconfirm title={`确认删除模板 #${node.id}？`} onConfirm={() => void deleteNode(node)}><Button danger type="link" size="small" loading={acting === `delete:${node.id}`}>删除</Button></Popconfirm></Space> },
        ]} />
      </Card>,
    }]} />
    <Modal title={editing ? `${mode === 'template' ? '编辑节点模板' : '编辑 v2node'} #${editing.id}` : mode === 'template' ? '保存为节点模板' : '新增 v2node'} open={modalOpen} width={1050} confirmLoading={saving} onCancel={() => setModalOpen(false)} onOk={() => form.submit()} okText={mode === 'template' ? editing?.is_template ? '更新模板' : '保存为模板' : '保存'}>
      <Spin spinning={!catalog}><Alert type="info" showIcon style={{ marginBottom: 16 }} message="Reality、后量子和 ECH 密钥由面板生成" description="本工具不会生成、保存或提交任何密钥材料。" />
        <Segmented block value={mode} options={[{ value: 'node', label: '节点模式' }, { value: 'template', label: '模板模式' }]} onChange={(value) => { setMode(value as NodeFormMode); setActiveSection('basic'); setSelectedSniId(undefined) }} style={{ marginBottom: 16 }} />
        {mode === 'template' && <Alert type="info" showIcon style={{ marginBottom: 16 }} message="填写模板名称，机器地址由系统留空" description="保存时自动打 template 标签、关闭订阅显示并使用占位 Host；域名与 REALITY SNI 留到开通实例时填写。修改模板不会影响已经开出来的节点。" />}
        <Form<NodeFormValues> form={form} layout="vertical" onFinish={(values) => void save(values)} onFinishFailed={({ errorFields }) => { if (catalog && capabilities && errorFields[0]) setActiveSection(tabForValidationPath(catalog, capabilities, errorFields[0].name)) }}>
          <Form.Item label="从预设开始"><Select allowClear value={selectedPresetKey} placeholder="选择预设填充表单" options={nodePresets.map((preset) => ({ value: preset.key, label: `${preset.label}${preset.autoDeployable ? ' · 可用于开机部署（需先保存为模板）' : ''}` }))} onChange={applyPreset} /></Form.Item>
          {selectedPreset && <Alert showIcon type={selectedPreset.autoDeployable ? 'info' : 'warning'} style={{ marginBottom: 16 }} message={selectedPreset.label} description={<><div>{selectedPreset.description}</div><div>注意：{selectedPreset.caveat}</div></>} />}
          {capabilities && <Tabs activeKey={activeSection} onChange={(key) => setActiveSection(key as NodeFormSection)} items={capabilities.sections.map((section) => ({
            key: section.key, label: section.label, children: sectionContent[section.key],
            forceRender: section.key === 'advanced',
          }))} />}
        </Form>
      </Spin>
    </Modal>
    <Modal title={healthNode ? `配置体检：${healthNode.name} (#${healthNode.id})` : '配置体检'} open={Boolean(healthNode)} footer={null} width={760} onCancel={() => setHealthNode(null)}><HealthReport health={healthNode?.config_health} /></Modal>
  </PageContainer>
}
