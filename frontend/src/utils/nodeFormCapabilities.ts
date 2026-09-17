import type {
  NodeFieldState,
  NodeFormCapabilityCatalog,
  NodeFormFieldDefinition,
  NodeFormMode,
  NodeFormSection,
  V2NodeProtocol,
} from '../api/client'

export interface NodeCapabilitySelection {
  protocol?: V2NodeProtocol | string
  tls?: number
  network?: string
  certMode?: string
  mode: NodeFormMode
  values?: Record<string, unknown>
}

export interface ResolvedNodeForm {
  fields: Record<string, NodeFormFieldDefinition>
  sections: Array<{ key: NodeFormSection; label: string }>
  protocolOptions: string[]
  jsonFields: string[]
}

function forMode(definition: NodeFormFieldDefinition, mode: NodeFormMode) {
  return {
    ...definition,
    state: mode === 'template' && definition.template_state
      ? definition.template_state
      : definition.state,
  }
}

function matches(definition: NodeFormFieldDefinition, selection: NodeCapabilitySelection) {
  if (definition.requires && !selection.values?.[definition.requires]) return false
  if (!definition.when) return true
  return Object.entries(definition.when).every(([field, expected]) => {
    const actual = field === 'network' ? selection.network : selection.values?.[field]
    return actual === expected
  })
}

export function resolveNodeFormCapabilities(
  catalog: NodeFormCapabilityCatalog,
  selection: NodeCapabilitySelection,
): ResolvedNodeForm {
  const fields: Record<string, NodeFormFieldDefinition> = {}
  for (const [field, definition] of Object.entries(catalog.common_fields)) {
    fields[field] = forMode(definition, selection.mode)
  }
  fields.protocol = {
    ...fields.protocol,
    options: Object.keys(catalog.protocols),
  }
  const protocol = selection.protocol ? catalog.protocols[selection.protocol as V2NodeProtocol] : undefined
  if (!protocol) {
    return { fields, sections: catalog.sections.filter((item) => item.key === 'basic'), protocolOptions: Object.keys(catalog.protocols), jsonFields: [] }
  }

  const tlsModes = protocol.tls_modes
  fields.tls = {
    section: 'security',
    state: tlsModes.length === 1 ? 'fixed' : 'required',
    value: tlsModes.length === 1 ? tlsModes[0] : undefined,
    options: tlsModes,
  }
  if (protocol.networks.length) {
    fields.network = {
      section: 'transport',
      state: protocol.networks.length === 1 ? 'fixed' : 'required',
      value: protocol.networks.length === 1 ? protocol.networks[0] : undefined,
      options: protocol.networks,
    }
  }
  for (const [field, definition] of Object.entries(
    catalog.transport_rules[selection.network || ''] || {},
  )) {
    fields[field] = forMode(definition, selection.mode)
  }
  for (const [field, definition] of Object.entries(protocol.protocol_fields)) {
    if (matches(definition, selection)) fields[field] = forMode(definition, selection.mode)
  }
  if (protocol.fixed_listen_ip) {
    fields.listen_ip = {
      ...fields.listen_ip,
      state: 'fixed',
      value: protocol.fixed_listen_ip,
    }
  }

  const security = catalog.security_rules[String(selection.tls)]
  if (security) {
    for (const [field, definition] of Object.entries(security.fields)) {
      fields[field] = forMode(definition, selection.mode)
    }
    const variant = selection.certMode && security.variants?.[selection.certMode]
    for (const [field, definition] of Object.entries(variant || {})) {
      fields[field] = forMode(definition, selection.mode)
    }
  }

  const jsonFields = protocol.json_fields.filter((field) => {
    if (field === 'tls_settings') return Number(selection.tls) > 0
    return true
  })
  const visible = new Set(Object.values(fields).map((field) => field.section))
  if (jsonFields.length) visible.add('advanced')
  return {
    fields,
    sections: catalog.sections.filter((section) => visible.has(section.key)),
    protocolOptions: Object.keys(catalog.protocols),
    jsonFields,
  }
}

export function fieldState(form: ResolvedNodeForm, field: string): NodeFieldState | undefined {
  return form.fields[field]?.state
}

export function renderedFieldNames(form: ResolvedNodeForm, section?: NodeFormSection): string[] {
  return Object.entries(form.fields)
    .filter(([, definition]) => !section || definition.section === section)
    .map(([field]) => field)
    .concat(section === 'advanced' || !section ? form.jsonFields.map((field) => `json:${field}`) : [])
}

export function fixedJsonValues(form: ResolvedNodeForm): Array<{
  field: string
  path: string[]
  value: unknown
}> {
  return Object.entries(form.fields).flatMap(([field, definition]) => (
    definition.state === 'fixed' && definition.json_field && definition.json_path
      ? [{ field: definition.json_field, path: definition.json_path, value: definition.value }]
      : []
  ))
}

export function tabForValidationPath(
  catalog: NodeFormCapabilityCatalog,
  form: ResolvedNodeForm,
  path: string | Array<string | number>,
): NodeFormSection {
  const parts = (Array.isArray(path) ? path : path.split('.')).map(String)
    .filter((part) => !/^\d+$/.test(part) && !['body', 'query'].includes(part))
  const root = parts[0] || ''
  if (catalog.nested_validation_sections[root]) {
    return catalog.nested_validation_sections[root]
  }
  return form.fields[root]?.section || (form.jsonFields.includes(root) ? 'advanced' : 'basic')
}

export function validationPathsFromError(error: unknown): string[] {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((item) => (item as { loc?: Array<string | number> }).loc || [])
      .filter((path) => path.length).map((path) => path.join('.'))
  }
  const text = typeof detail === 'string' ? detail : error instanceof Error ? error.message : ''
  return text.split(';').map((part) => part.trim().match(/^([a-z_]+(?:\.[a-z_]+)*)\s*:/i)?.[1])
    .filter((path): path is string => Boolean(path))
}

export function parseJsonObject(raw: string | undefined, field: string): Record<string, unknown> {
  if (!raw?.trim()) return {}
  const value = JSON.parse(raw)
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error(`${field} 必须是 JSON 对象`)
  }
  return value as Record<string, unknown>
}

export function updateJsonText(
  raw: string | undefined,
  field: string,
  changes: Record<string, unknown>,
): string {
  const next = { ...parseJsonObject(raw, field) }
  for (const [key, value] of Object.entries(changes)) {
    if (value === undefined || value === null || value === '') delete next[key]
    else next[key] = value
  }
  return JSON.stringify(next, null, 2)
}

export function readJsonPath(
  raw: string | undefined,
  field: string,
  path: string[],
): unknown {
  let value: unknown = parseJsonObject(raw, field)
  for (const part of path) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
    value = (value as Record<string, unknown>)[part]
  }
  return value
}

export function updateJsonPath(
  raw: string | undefined,
  field: string,
  path: string[],
  value: unknown,
): string {
  const root = parseJsonObject(raw, field)
  let cursor = root
  path.forEach((part, index) => {
    if (index === path.length - 1) {
      if (value === undefined || value === null || value === '') delete cursor[part]
      else cursor[part] = value
      return
    }
    const child = cursor[part]
    if (!child || typeof child !== 'object' || Array.isArray(child)) cursor[part] = {}
    cursor = cursor[part] as Record<string, unknown>
  })
  return JSON.stringify(root, null, 2)
}

export function generateObfsPassword(length = 24): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_'
  const bytes = new Uint8Array(length)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (value) => alphabet[value % alphabet.length]).join('')
}

/** REALITY short_id is a hex string of even length (up to 16 chars); 8 matches the panel's own default length. */
export function generateShortId(length = 8): string {
  const alphabet = '0123456789abcdef'
  const bytes = new Uint8Array(length)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (value) => alphabet[value % alphabet.length]).join('')
}

/**
 * A preset that turns on obfs must also hand over a password, or the panel's own
 * "obfs set -> obfs_password required" rule blocks the save the preset promised.
 * Generating one fresh here (rather than baking a fixed value into the preset) keeps
 * it unique per node instead of a shared secret every use of the preset would repeat.
 */
export function withBackfilledObfsPassword<T extends { obfs?: string; obfs_password?: string }>(
  fields: T,
): T {
  if (fields.obfs && !fields.obfs_password) {
    return { ...fields, obfs_password: generateObfsPassword() }
  }
  return fields
}
