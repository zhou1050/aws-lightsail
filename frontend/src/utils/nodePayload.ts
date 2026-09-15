import type { NodeFormCapabilityCatalog, NodeFormMode, V2NodeProtocol } from '../api/client'
import type { ResolvedNodeForm } from './nodeFormCapabilities'

export const NODE_JSON_FIELDS = [
  'tls_settings', 'network_settings', 'encryption_settings', 'padding_scheme',
] as const

type PayloadValues = Record<string, unknown>

export const SERVER_PORT_LOCKED_HINT =
  '后端监听端口创建后不允许通过更新接口修改；如需更换，请新建节点或保存为新模板。'

/**
 * server_port can only be chosen when a record is created. The save will be an
 * update — and the backend refuses a changed listener — when editing an existing
 * node, or when editing an existing template in template mode. Saving an existing
 * ordinary node as a new template is a create, so the port stays editable there.
 */
export function isServerPortLocked(
  mode: NodeFormMode,
  editing: { is_template?: boolean } | null | undefined,
): boolean {
  if (!editing) return false
  return mode === 'template' ? Boolean(editing.is_template) : true
}

export function mergeNodeFormValues(
  preset: PayloadValues | undefined,
  submitted: PayloadValues,
  current: PayloadValues,
): PayloadValues {
  const defined = (source: PayloadValues) => Object.fromEntries(
    Object.entries(source).filter(([, value]) => value !== undefined),
  )
  return { ...preset, ...defined(submitted), ...defined(current) }
}

function parseJsonValue(raw: unknown, field: string): unknown {
  if (raw == null || raw === '') return undefined
  if (typeof raw !== 'string') return raw
  try { return JSON.parse(raw) }
  catch { throw new Error(`${field}: 不是有效 JSON`) }
}

function protocolOwnedFields(catalog: NodeFormCapabilityCatalog): Set<string> {
  return new Set(Object.values(catalog.protocols).flatMap((item) => Object.keys(item.protocol_fields)))
}

export function inapplicableNodeFieldResets(
  catalog: NodeFormCapabilityCatalog,
  form: ResolvedNodeForm,
): PayloadValues {
  const protectedFields = new Set([
    ...Object.keys(catalog.common_fields),
    ...Object.keys(catalog.compatibility_defaults),
  ])
  const resets: PayloadValues = {}
  protocolOwnedFields(catalog).forEach((field) => {
    if (!protectedFields.has(field) && !form.fields[field]) resets[field] = undefined
  })
  for (const field of NODE_JSON_FIELDS) {
    if (!form.jsonFields.includes(field)) resets[field] = ''
  }
  return resets
}

export function normalizeClientPort(value: unknown, allowsRange: boolean): number | string {
  const text = String(value ?? '').trim()
  const match = /^(\d+)(?:-(\d+))?$/.exec(text)
  if (!match) throw new Error('客户端端口必须是 1-65535 的单端口或起-止范围')
  const start = Number(match[1])
  const end = match[2] === undefined ? start : Number(match[2])
  if (start < 1 || end > 65535 || start > end) {
    throw new Error('客户端端口必须是 1-65535 的单端口或起-止范围')
  }
  if (match[2] !== undefined && !allowsRange) {
    throw new Error('只有 hysteria2 / tuic 允许使用客户端端口范围')
  }
  return match[2] === undefined ? start : `${start}-${end}`
}

export function buildNodePayload(
  values: PayloadValues,
  catalog: NodeFormCapabilityCatalog,
  form: ResolvedNodeForm,
  mode: NodeFormMode,
): PayloadValues {
  const protocol = String(values.protocol || '') as V2NodeProtocol
  const protocolRule = catalog.protocols[protocol]
  if (!protocolRule) throw new Error('protocol: 不受支持')

  const protectedFields = new Set([
    ...Object.keys(catalog.common_fields),
    ...Object.keys(catalog.compatibility_defaults),
  ])
  const cleaned: PayloadValues = { ...values }
  protocolOwnedFields(catalog).forEach((field) => {
    if (!protectedFields.has(field) && !form.fields[field]) delete cleaned[field]
  })

  const candidate: PayloadValues = {
    ...catalog.compatibility_defaults,
    ...cleaned,
    ...protocolRule.submit_defaults,
  }
  candidate.port = normalizeClientPort(candidate.port, protocolRule.allows_port_range)
  for (const field of catalog.submit_contract.binary_fields) {
    if (field in candidate) candidate[field] = candidate[field] ? 1 : 0
  }

  const activeJsonFields = protocolRule.json_fields.filter((field) => (
    field !== 'tls_settings' || Number(candidate.tls) > 0
  ))
  for (const field of NODE_JSON_FIELDS) delete candidate[field]
  for (const field of activeJsonFields) {
    const parsed = parseJsonValue(values[field], field)
    if (parsed !== undefined) candidate[field] = parsed
  }

  if (mode === 'template') {
    candidate.host = '0.0.0.0'
    candidate.show = 0
    const tags = Array.isArray(candidate.tags) ? candidate.tags.map(String) : []
    candidate.tags = Array.from(new Set([...tags, 'template']))
    if (candidate.tls_settings && typeof candidate.tls_settings === 'object' && !Array.isArray(candidate.tls_settings)) {
      const settings = { ...(candidate.tls_settings as Record<string, unknown>) }
      delete settings.server_name
      if (Number(candidate.tls) === 2) delete settings.dest
      candidate.tls_settings = settings
    }
  }

  const accepted = new Set(catalog.submit_contract.fields)
  return Object.fromEntries(Object.entries(candidate).filter(([field, value]) => (
    accepted.has(field) && value !== '' && value !== undefined && value !== null
  )))
}
