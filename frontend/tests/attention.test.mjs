import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

async function load(relative) {
  const source = await readFile(new URL(relative, import.meta.url), 'utf8')
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
  return outputText
}

// attention.ts imports status.ts for the Chinese status labels; inline it so the
// module graph resolves inside the data: URL import.
const statusJs = await load('../src/utils/status.ts')
const attentionJs = (await load('../src/utils/attention.ts')).replace(
  /import\s*\{[^}]*\}\s*from\s*'\.\/status'/,
  statusJs.replace(/export /g, ''),
)
const mod = await import(`data:text/javascript;base64,${Buffer.from(attentionJs).toString('base64')}`)

const instance = (overrides) => ({ region: 'ap-east-1', name: 'hk', credential_id: 1, ...overrides })

test('unreachable nodes come first and carry the panel wording', () => {
  const items = mod.buildAttentionItems({
    instances: [
      instance({ name: 'ok', monitor_status: 'healthy' }),
      instance({ name: 'quiet', monitor_status: 'panel_only' }),
      instance({ name: 'maybe', monitor_status: 'signal_mismatch', monitor_message: '疑似封锁' }),
      instance({ name: 'down', monitor_status: 'service_down', monitor_message: '两路信号都失败' }),
    ],
  })
  assert.deepEqual(items.map((item) => item.severity), ['error', 'warning'])
  assert.match(items[0].title, /down（ap-east-1）服务故障/)
  assert.equal(items[0].detail, '两路信号都失败')
  // healthy is not an alert, and panel_only is the normal state for UDP nodes.
  assert.equal(items.some((item) => item.key.includes('ok') || item.key.includes('quiet')), false)
})

test('traffic warns before the instance is stopped, not after', () => {
  const rows = [
    { region: 'us-east-1', name: 'quiet', total_gb: 100, limit_gb: 1024, over_limit: false },
    { region: 'ap-northeast-1', name: 'near', total_gb: 900, limit_gb: 1024, over_limit: false },
    { region: 'ap-northeast-1', name: 'over', total_gb: 1060, limit_gb: 1024, over_limit: true },
  ]
  const items = mod.buildAttentionItems({ trafficRows: rows })
  assert.deepEqual(items.map((item) => item.severity), ['error', 'warning'])
  assert.match(items.find((item) => item.key.endsWith('over')).title, /已超限/)
  assert.match(items.find((item) => item.key.endsWith('near')).detail, /88%/)
  assert.equal(items.some((item) => item.key.endsWith('quiet')), false)
})

test('unresolved consistency findings are surfaced', () => {
  const items = mod.buildAttentionItems({ unresolvedConsistency: 3 })
  assert.deepEqual(items.map((item) => item.key), ['consistency'])
  assert.match(items[0].title, /3 项未处理/)
})

test('a paused rotation asks for a human instead of staying silent', () => {
  const items = mod.buildAttentionItems({
    instances: [instance({ name: 'us', monitor_status: 'needs_confirmation', monitor_message: '监控端口 TCP 443 没有在 Lightsail 防火墙放行' })],
  })
  assert.equal(items.length, 1)
  assert.equal(items[0].severity, 'warning')
  assert.match(items[0].detail, /防火墙/)
})

test('a healthy deployment produces an empty list', () => {
  assert.deepEqual(mod.buildAttentionItems({
    instances: [instance({ monitor_status: 'healthy' })],
    trafficRows: [{ region: 'us-east-1', name: 'a', total_gb: 1, limit_gb: 1024, over_limit: false }],
    unresolvedConsistency: 0,
  }), [])
})


test('warns at exactly 80 percent without requiring automatic shutdown', () => {
  const items = mod.buildAttentionItems({ trafficRows: [
    { name: 'before', region: 'r', credential_id: 1, total_gb: 79.99, limit_gb: 100, over_limit: false },
    { name: 'at80', region: 'r', credential_id: 2, total_gb: 80, limit_gb: 100, over_limit: false },
  ] })
  assert.equal(items.length, 1)
  assert.match(items[0].title, /at80/)
})
