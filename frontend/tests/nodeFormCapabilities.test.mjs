import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const sourceUrl = new URL('../src/utils/nodeFormCapabilities.ts', import.meta.url)
const source = await readFile(sourceUrl, 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

const field = (section, state = 'optional', extra = {}) => ({ section, state, ...extra })
const catalog = {
  version: 1,
  default_protocol: 'vless',
  sections: [
    ['basic', '1. 基础'], ['security', '2. 安全与证书'], ['transport', '3. 传输'],
    ['protocol', '4. 协议特有'], ['advanced', '5. 高级'],
  ].map(([key, label]) => ({ key, label })),
  common_fields: {
    group_id: field('basic', 'required'), name: field('basic', 'required'),
    host: field('basic', 'required', { template_state: 'optional' }), port: field('basic', 'required'),
    server_port: field('basic', 'required'), protocol: field('basic', 'required'), rate: field('basic', 'required'),
    listen_ip: field('advanced'),
  },
  security_rules: {
    0: { fields: {} },
    1: { fields: { cert_mode: field('security', 'required', { json_field: 'tls_settings', json_path: ['cert_mode'], options: ['self', 'http', 'dns'] }) },
      variants: { self: { allow_insecure: field('security', 'fixed', { value: '1', json_field: 'tls_settings', json_path: ['allow_insecure'] }) },
        http: { server_name: field('security', 'required', { template_state: 'optional', json_field: 'tls_settings', json_path: ['server_name'] }) } } },
    2: { fields: {
      dest: field('security', 'required', { template_state: 'optional', json_field: 'tls_settings', json_path: ['dest'] }),
      server_name: field('security', 'required', { template_state: 'optional', json_field: 'tls_settings', json_path: ['server_name'] }),
    } },
  },
  transport_rules: { tcp: {}, xhttp: { transport_mode: field('transport', 'required', { json_field: 'network_settings', json_path: ['mode'] }) } },
  compatibility_defaults: {}, nested_validation_sections: { tls_settings: 'security', network_settings: 'transport' },
  protocols: {
    hysteria2: { tls_modes: [1], networks: [], protocol_fields: {
      up_mbps: field('protocol', 'required'), down_mbps: field('protocol', 'required'), obfs: field('protocol'),
      obfs_password: field('protocol', 'required', { requires: 'obfs' }),
    }, fixed_listen_ip: '0.0.0.0', json_fields: ['tls_settings'], reality_sni_library: false, allows_port_range: true, submit_defaults: { network: 'tcp' } },
    vless: { tls_modes: [0, 1, 2], networks: ['tcp', 'xhttp'], protocol_fields: {
      flow: field('protocol', 'optional', { when: { network: 'tcp' } }), encryption: field('protocol'),
      trusted_x_forwarded_for: field('advanced', 'required', { when: { listen_ip: '127.0.0.1' }, json_field: 'network_settings', json_path: ['trusted_x_forwarded_for'], must_include: 'X-V2Node-Proxy' }),
    }, json_fields: ['tls_settings', 'network_settings', 'encryption_settings'], reality_sni_library: true, allows_port_range: false, submit_defaults: {} },
    anytls: { tls_modes: [1, 2], networks: ['tcp', 'xhttp'], protocol_fields: { padding_scheme: field('protocol') },
      json_fields: ['tls_settings', 'network_settings', 'padding_scheme'], reality_sni_library: false, allows_port_range: false, submit_defaults: {} },
  },
}

test('hysteria2 hides transport and every inapplicable field', () => {
  const form = mod.resolveNodeFormCapabilities(catalog, { protocol: 'hysteria2', tls: 1, certMode: 'self', mode: 'node', values: {} })
  assert.equal(form.sections.some(({ key }) => key === 'transport'), false)
  for (const name of ['network', 'network_settings', 'flow', 'cipher', 'encryption', 'congestion_control', 'padding_scheme']) assert.equal(form.fields[name], undefined)
  assert.equal(form.fields.up_mbps.state, 'required')
  assert.equal(form.fields.down_mbps.state, 'required')
})

test('vless reality fields are optional but template name remains required', () => {
  const node = mod.resolveNodeFormCapabilities(catalog, { protocol: 'vless', tls: 2, network: 'xhttp', mode: 'node', values: {} })
  assert.equal(node.fields.dest.state, 'required')
  assert.equal(node.fields.server_name.state, 'required')
  const template = mod.resolveNodeFormCapabilities(catalog, { protocol: 'vless', tls: 2, network: 'xhttp', mode: 'template', values: {} })
  assert.equal(template.fields.dest.state, 'optional')
  assert.equal(template.fields.server_name.state, 'optional')
  assert.equal(template.fields.name.state, 'required')
  assert.equal(template.fields.host.state, 'optional')
})

test('self has fixed allow_insecure and validation paths select their section', () => {
  const form = mod.resolveNodeFormCapabilities(catalog, { protocol: 'hysteria2', tls: 1, certMode: 'self', mode: 'node', values: {} })
  assert.deepEqual(mod.fixedJsonValues(form), [{ field: 'tls_settings', path: ['allow_insecure'], value: '1' }])
  assert.equal(mod.tabForValidationPath(catalog, form, ['body', 'tls_settings', 'cert_mode']), 'security')
  assert.equal(mod.tabForValidationPath(catalog, form, 'network_settings'), 'transport')
  assert.equal(mod.tabForValidationPath(catalog, form, 'up_mbps'), 'protocol')
  assert.deepEqual(mod.validationPathsFromError({ response: { data: { detail: 'network_settings: validation.required; host: validation.required' } } }), ['network_settings', 'host'])
})

test('capability interpreter contains no protocol matrix copy', () => {
  for (const protocol of ['shadowsocks', 'vmess', 'vless', 'trojan', 'tuic', 'hysteria2', 'anytls']) {
    assert.equal(source.includes(`'${protocol}'`), false)
    assert.equal(source.includes(`"${protocol}"`), false)
  }
})

test('trusted forwarded marker is shown only for vless nginx cover', () => {
  const nginx = mod.resolveNodeFormCapabilities(catalog, { protocol: 'vless', tls: 1, network: 'xhttp', certMode: 'http', mode: 'node', values: { listen_ip: '127.0.0.1' } })
  assert.equal(nginx.fields.trusted_x_forwarded_for.state, 'required')
  assert.equal(nginx.fields.trusted_x_forwarded_for.must_include, 'X-V2Node-Proxy')
  const direct = mod.resolveNodeFormCapabilities(catalog, { protocol: 'vless', tls: 1, network: 'xhttp', certMode: 'http', mode: 'node', values: { listen_ip: '0.0.0.0' } })
  assert.equal(direct.fields.trusted_x_forwarded_for, undefined)
  for (const mode of ['node', 'template']) {
    const hy2 = mod.resolveNodeFormCapabilities(catalog, { protocol: 'hysteria2', tls: 1, certMode: 'self', mode, values: { listen_ip: '127.0.0.1' } })
    assert.equal(hy2.fields.trusted_x_forwarded_for, undefined)
  }
})

test('generateShortId produces an even-length lowercase hex string', () => {
  const id = mod.generateShortId()
  assert.equal(id.length, 8)
  assert.match(id, /^[0-9a-f]{8}$/)
  assert.notEqual(id, mod.generateShortId())
})
