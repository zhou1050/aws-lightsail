import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const sourceUrl = new URL('../src/utils/nodeTemplates.ts', import.meta.url)
const source = await readFile(sourceUrl, 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

const template = (overrides = {}) => ({
  id: 7, type: 'v2node', name: '__template__', host: '0.0.0.0', port: 443,
  server_port: 443, group_id: [1], protocol: 'vless', tls: 2, network: 'xhttp',
  disable_sni: 0, zero_rtt_handshake: 0, rate: 1, tags: ['template'], show: 0,
  is_template: true, config_health: { ok: true, has_errors: false, status: 'healthy', issues: [] },
  template_requirements: { cert_mode: null, needs_domain: false, needs_reality_sni: true, has_fixed_reality_sni: false },
  ...overrides,
})

test('templates with errors are disabled and explain why', () => {
  const bad = template({ config_health: { ok: false, has_errors: true, status: 'error', issues: [
    { code: 'missing', field: 'up_mbps', severity: 'error', message: '缺少 up_mbps。', fix: '请填写上行带宽。' },
  ] } })
  const [option] = mod.templateOptions([bad])
  assert.equal(option.disabled, true)
  assert.match(option.label, /缺少 up_mbps/)
  assert.match(option.label, /请填写上行带宽/)
})

test('template requirements drive only domain or reality SNI inputs', () => {
  assert.deepEqual(mod.templateLaunchFields(template({ template_requirements: {
    cert_mode: 'http', needs_domain: true, needs_reality_sni: false, has_fixed_reality_sni: false,
  } })), { domain: true, sni: false })
  assert.deepEqual(mod.templateLaunchFields(template()), { domain: false, sni: true })
  assert.deepEqual(mod.templateLaunchFields(template({ protocol: 'hysteria2', tls: 1, template_requirements: {
    cert_mode: 'self', needs_domain: false, needs_reality_sni: false, has_fixed_reality_sni: false,
  } })), { domain: false, sni: false })
})

test('reality template SNI picker exposes only qualified unbound entries', () => {
  const entries = [
    { id: 1, domain: 'free.example', qualified: true, bound_node_id: null },
    { id: 2, domain: 'busy.example', qualified: true, bound_node_id: 9 },
    { id: 3, domain: 'bad.example', qualified: false, bound_node_id: null },
  ]
  assert.deepEqual(mod.availableTemplateSni(entries).map((entry) => entry.id), [1])
})
