import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/nodePayload.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

const field = (section, state = 'optional') => ({ section, state })
const catalog = {
  common_fields: {
    group_id: field('basic', 'required'), name: field('basic', 'required'), host: field('basic', 'required'),
    port: field('basic', 'required'), server_port: field('basic', 'required'), protocol: field('basic', 'required'),
    rate: field('basic', 'required'), listen_ip: field('advanced'), tags: field('advanced'), show: field('advanced'),
  },
  compatibility_defaults: { disable_sni: 0, zero_rtt_handshake: 0 },
  submit_contract: {
    fields: ['group_id', 'name', 'host', 'port', 'server_port', 'protocol', 'tls', 'network',
      'disable_sni', 'zero_rtt_handshake', 'rate', 'listen_ip', 'tls_settings', 'flow',
      'network_settings', 'trusted_x_forwarded_for', 'encryption', 'encryption_settings',
      'udp_relay_mode', 'congestion_control', 'cipher', 'up_mbps', 'down_mbps', 'obfs',
      'obfs_password', 'padding_scheme', 'tags', 'show', 'sort'],
    binary_fields: ['disable_sni', 'zero_rtt_handshake', 'show'],
  },
  protocols: {
    vless: { protocol_fields: { flow: field('protocol'), encryption: field('protocol'), encryption_settings: field('protocol'), trusted_x_forwarded_for: field('advanced') }, json_fields: ['tls_settings', 'network_settings', 'encryption_settings'], submit_defaults: {}, allows_port_range: false },
    hysteria2: { protocol_fields: { up_mbps: field('protocol'), down_mbps: field('protocol'), obfs: field('protocol'), obfs_password: field('protocol') }, json_fields: ['tls_settings'], submit_defaults: { network: 'tcp' }, allows_port_range: true },
    tuic: { protocol_fields: { udp_relay_mode: field('protocol'), congestion_control: field('protocol'), disable_sni: field('protocol'), zero_rtt_handshake: field('protocol') }, json_fields: ['tls_settings'], submit_defaults: { network: 'tcp' }, allows_port_range: true },
  },
}

const hy2Form = {
  fields: {
    group_id: field('basic'), name: field('basic'), host: field('basic'), port: field('basic'),
    server_port: field('basic'), protocol: field('basic'), rate: field('basic'), tls: field('security'),
    listen_ip: field('advanced'), up_mbps: field('protocol'), down_mbps: field('protocol'),
    obfs: field('protocol'), obfs_password: field('protocol'), tags: field('advanced'), show: field('advanced'),
  },
  jsonFields: ['tls_settings'], sections: [], protocolOptions: [],
}

const switchedValues = {
  group_id: [1], name: '__probe__hy2-range', host: 'stale.example', port: '52000-53000',
  server_port: 52000, protocol: 'hysteria2', tls: 1, rate: 1, listen_ip: '0.0.0.0',
  tls_settings: JSON.stringify({ cert_mode: 'self', allow_insecure: '1' }), up_mbps: 0,
  down_mbps: 0, obfs: 'salamander', obfs_password: 'generated-test-value', show: false,
  disable_sni: null, zero_rtt_handshake: null,
  flow: 'xtls-rprx-vision', encryption: 'mlkem', encryption_settings: '{"padding":"old"}',
  trusted_x_forwarded_for: ['X-V2Node-Proxy'], network_settings: '{"mode":"auto"}',
}

test('vless to hysteria2 template payload removes stale fields and keeps panel flags numeric', () => {
  const payload = mod.buildNodePayload(switchedValues, catalog, hy2Form, 'template')
  assert.equal(payload.name, '__probe__hy2-range')
  assert.equal(payload.host, '0.0.0.0')
  assert.equal(payload.port, '52000-53000')
  assert.equal(payload.network, 'tcp')
  assert.deepEqual(payload.tls_settings, { cert_mode: 'self', allow_insecure: '1' })
  assert.equal(payload.disable_sni, 0)
  assert.equal(payload.zero_rtt_handshake, 0)
  assert.equal(payload.show, 0)
  for (const stale of ['flow', 'encryption', 'encryption_settings', 'trusted_x_forwarded_for', 'network_settings']) {
    assert.equal(stale in payload, false, stale)
  }
})

test('only range-capable protocols accept a range and existing range text is preserved', () => {
  assert.equal(mod.normalizeClientPort('50000-53000', true), '50000-53000')
  assert.throws(() => mod.normalizeClientPort('50000-53000', false), /只有 hysteria2 \/ tuic/)
  for (const invalid of ['0-2', '2-1', '1-70000', '1-2-3']) {
    assert.throws(() => mod.normalizeClientPort(invalid, true))
  }
})

test('two template payloads retain distinct user names', () => {
  const first = mod.buildNodePayload({ ...switchedValues, name: 'HY2-真实证书-100M' }, catalog, hy2Form, 'template')
  const second = mod.buildNodePayload({ ...switchedValues, name: 'HY2-自签-50M' }, catalog, hy2Form, 'template')
  assert.deepEqual([first.name, second.name], ['HY2-真实证书-100M', 'HY2-自签-50M'])
})

test('trusted_x_forwarded_for is submitted only for the vless loopback form', () => {
  const values = {
    ...switchedValues,
    protocol: 'vless',
    port: 443,
    listen_ip: '127.0.0.1',
    trusted_x_forwarded_for: ['X-V2Node-Proxy'],
  }
  const loopbackForm = {
    ...hy2Form,
    fields: { ...hy2Form.fields, trusted_x_forwarded_for: field('advanced', 'required') },
    jsonFields: [],
  }
  const loopback = mod.buildNodePayload(values, catalog, loopbackForm, 'node')
  assert.deepEqual(loopback.trusted_x_forwarded_for, ['X-V2Node-Proxy'])

  const direct = mod.buildNodePayload({ ...values, listen_ip: '0.0.0.0' }, catalog, {
    ...loopbackForm,
    fields: Object.fromEntries(Object.entries(loopbackForm.fields).filter(([name]) => name !== 'trusted_x_forwarded_for')),
  }, 'node')
  assert.equal('trusted_x_forwarded_for' in direct, false)
})

test('panel compatibility fields are never reset as protocol-only fields', () => {
  const resets = mod.inapplicableNodeFieldResets(catalog, hy2Form)
  assert.equal('disable_sni' in resets, false)
  assert.equal('zero_rtt_handshake' in resets, false)
  assert.equal(resets.flow, undefined)
})

test('preset JSON survives lazy form fields while explicit edits still win', () => {
  const merged = mod.mergeNodeFormValues(
    { tls_settings: '{"cert_mode":"self"}', flow: 'stale' },
    { tls_settings: undefined, name: 'submitted' },
    { tls_settings: undefined, name: 'current', flow: '' },
  )
  assert.equal(merged.tls_settings, '{"cert_mode":"self"}')
  assert.equal(merged.name, 'current')
  assert.equal(merged.flow, '')
})

test('server_port is locked only when the save updates an existing record', () => {
  // Editing an existing template in template mode is a PUT: the listener cannot change.
  assert.equal(mod.isServerPortLocked('template', { id: 36, is_template: true }), true)
  // Editing an existing ordinary node is a PATCH: the listener cannot change.
  assert.equal(mod.isServerPortLocked('node', { id: 14, is_template: false }), true)
  // Creating a node, or saving a brand-new template, may choose the listener.
  assert.equal(mod.isServerPortLocked('node', null), false)
  assert.equal(mod.isServerPortLocked('template', null), false)
  // Saving an existing ordinary node as a NEW template is a POST, so it stays editable.
  assert.equal(mod.isServerPortLocked('template', { id: 14, is_template: false }), false)
  assert.equal(
    mod.SERVER_PORT_LOCKED_HINT,
    '后端监听端口创建后不允许通过更新接口修改；如需更换，请新建节点或保存为新模板。',
  )
})

test('a locked server_port is still submitted so the backend can compare it with the panel', () => {
  // The panel save endpoint requires every field; the backend verifies equality and then
  // echoes the panel's raw value. Dropping the field in the browser would break the save.
  const payload = mod.buildNodePayload(
    { ...switchedValues, server_port: 443, port: '443' }, catalog, hy2Form, 'template',
  )
  assert.equal(payload.server_port, 443)
})
