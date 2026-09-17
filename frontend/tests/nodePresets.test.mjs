import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/nodePresets.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const { nodePresets } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const preset = (key) => nodePresets.find((item) => item.key === key)
const json = (value) => (value ? JSON.parse(value) : {})

const capabilitiesSource = await readFile(new URL('../src/utils/nodeFormCapabilities.ts', import.meta.url), 'utf8')
const { outputText: capabilitiesJs } = ts.transpileModule(capabilitiesSource, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const { withBackfilledObfsPassword } = await import(`data:text/javascript;base64,${Buffer.from(capabilitiesJs).toString('base64')}`)

test('post-quantum REALITY preset sends only mode and ticket, never key material or SNI', () => {
  const item = preset('vless-xhttp-reality-mlkem')
  assert.equal(item.fields.protocol, 'vless')
  assert.equal(item.fields.tls, 2)
  assert.equal(item.fields.network, 'xhttp')
  assert.deepEqual(json(item.fields.network_settings), { mode: 'auto' })
  assert.equal(item.fields.encryption, 'mlkem768x25519plus')
  assert.deepEqual(json(item.fields.encryption_settings), { mode: 'native', ticket: '600s' })
  assert.equal(item.fields.flow, '')
  assert.equal(item.autoDeployable, true)
})

test('HY2 real-certificate preset hops 50000-53000 to UDP 443 without obfs', () => {
  const item = preset('hysteria2-http-port-hopping')
  assert.equal(item.fields.protocol, 'hysteria2')
  assert.equal(item.fields.port, '50000-53000')
  assert.equal(item.fields.server_port, 443)
  assert.deepEqual(json(item.fields.tls_settings), { cert_mode: 'http' })
  assert.equal(item.fields.up_mbps, 0)
  assert.equal(item.fields.down_mbps, 0)
  assert.equal(item.fields.obfs, '')
  assert.equal(item.fields.network, undefined)
})

test('AnyTLS real-certificate preset uses HTTP-01 instead of self-signed', () => {
  const item = preset('anytls-http')
  assert.equal(item.fields.protocol, 'anytls')
  assert.equal(item.fields.network, 'tcp')
  assert.deepEqual(json(item.fields.tls_settings), { cert_mode: 'http' })
})

test('no preset pins an SNI, domain or generated key', () => {
  for (const item of nodePresets) {
    const tls = json(item.fields.tls_settings)
    const encryption = json(item.fields.encryption_settings)
    for (const field of ['dest', 'server_name', 'server_names', 'private_key', 'public_key', 'short_id']) {
      assert.equal(tls[field], undefined, `${item.key} tls_settings.${field}`)
    }
    assert.equal(encryption.private_key, undefined, `${item.key} encryption private_key`)
  }
  for (const key of ['vless-xhttp-reality-auto', 'vless-xhttp-reality-packet-up', 'vless-tcp-reality-vision', 'vless-xhttp-reality-mlkem']) {
    assert.doesNotMatch(preset(key).caveat, /人工填写/)
    assert.match(preset(key).caveat, /开通实例时从 SNI 库选择/)
  }
})

test('applying a preset that turns on obfs never leaves obfs_password empty', () => {
  // hysteria2-standard once set obfs='salamander' without obfs_password, which the
  // panel's own capability catalog requires as soon as obfs is set: selecting that
  // preset in Nodes.tsx blocked on a "please fill Obfs Password" validation error
  // until the admin noticed and clicked "generate" by hand. Nodes.tsx.applyPreset
  // now runs every preset's fields through this backfill before handing them to the form.
  for (const item of nodePresets) {
    const applied = withBackfilledObfsPassword(item.fields)
    if (item.fields.obfs) {
      assert.ok(applied.obfs_password, `${item.key} sets obfs but applyPreset left obfs_password empty`)
    } else {
      assert.equal(applied.obfs_password, item.fields.obfs_password, `${item.key} obfs_password should be untouched when obfs is off`)
    }
  }
})
