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

const sniSource = await readFile(new URL('../src/utils/nodeSni.ts', import.meta.url), 'utf8')
const sniMod = await import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(sniSource, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText).toString('base64')}`)
const validatorModule = await import('@rc-component/async-validator')
const Schema = validatorModule.default.default || validatorModule.default
const hy2 = (certMode) => template({ protocol: 'hysteria2', tls: 1, network: null, tls_settings: { cert_mode: certMode },
  template_requirements: { cert_mode: certMode, needs_domain: certMode !== 'self', needs_reality_sni: false, has_fixed_reality_sni: false } })

test('launch SNI picker lists qualified unoccupied entries with note labels and note search', () => {
  const options = mod.availableTemplateSni([
    { id: 1, domain: 'e27.co', note: '新加坡', qualified: true, bound_node_id: null },
    { id: 2, domain: 'sourcing.hktdc.com', note: '日本', qualified: true, bound_node_type: 'v2node', bound_node_id: 8 },
    { id: 3, domain: 'juejin.cn', note: '国内', qualified: false, bound_node_id: null },
    { id: 4, domain: 'plain.example', qualified: true, bound_node_id: null },
  ]).map(sniMod.sniEntryOption)
  assert.deepEqual(options.map((option) => [option.value, option.label]), [[1, '新加坡 · e27.co'], [4, 'plain.example']])
  assert.deepEqual(options.filter((option) => sniMod.filterSniOption('新加坡', option)).map((option) => option.value), [1])
  assert.equal(options.some((option) => option.label.includes('占用')), false)
})

test('vless tls=2 template without fixed SNI announces REALITY SNI requirement', () => {
  assert.equal(mod.templateRequirementText(template()), '开通时需选择 REALITY SNI')
  assert.match(mod.templateOptions([template()])[0].label, /开通时需选择 REALITY SNI/)
})

test('REALITY template SNI field is required: empty selection fails the form rule', async () => {
  assert.equal(mod.templateLaunchFields(template()).sni, true)
  const validator = new Schema({ template_sni_id: mod.templateSniRules })
  await assert.rejects(validator.validate({ template_sni_id: undefined }), (error) => {
    assert.deepEqual(error.errors.map((item) => item.message), ['请选择一个未占用的合格 SNI'])
    return true
  })
  await validator.validate({ template_sni_id: 1 })
})

test('HY2 http/dns template requires only the instance domain, never SNI', () => {
  for (const certMode of ['http', 'dns']) {
    assert.deepEqual(mod.templateLaunchFields(hy2(certMode)), { domain: true, sni: false })
    assert.equal(mod.templateRequirementText(hy2(certMode)), '开通时需填写实例域名')
  }
})

test('HY2 self template shows neither domain nor SNI input', () => {
  assert.deepEqual(mod.templateLaunchFields(hy2('self')), { domain: false, sni: false })
  assert.equal(mod.templateRequirementText(hy2('self')), '无需额外域名或 SNI')
  assert.match(mod.templateOptions([hy2('self')])[0].label, /无需额外域名或 SNI/)
})

test('fixed SNI REALITY template still requires selection and warns that leftovers are ignored', () => {
  const fixed = template({ tls_settings: { dest: 'fixed.example', server_name: 'fixed.example' },
    template_requirements: { cert_mode: null, needs_domain: false, needs_reality_sni: true, has_fixed_reality_sni: true } })
  assert.equal(mod.templateRequirementText(fixed), '开通时需选择 REALITY SNI')
  assert.deepEqual(mod.templateLaunchFields(fixed), { domain: false, sni: true })
  assert.match(mod.templateFixedSniWarning(fixed), /残留了写死的 SNI，将被忽略，以此处选择为准/)
  assert.equal(mod.templateSniColumnText(fixed), '是（开通时选择，模板残留 SNI 将被覆盖）')
})

test('clean REALITY and non-REALITY templates show no leftover SNI warning', () => {
  assert.equal(mod.templateFixedSniWarning(template()), null)
  assert.equal(mod.templateSniColumnText(template()), '是（开通时选择）')
  assert.equal(mod.templateFixedSniWarning(hy2('self')), null)
  assert.equal(mod.templateSniColumnText(hy2('http')), '否')
})
