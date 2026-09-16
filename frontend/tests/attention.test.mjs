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

test('a template whose config check fails is reported like a broken node', () => {
  const items = mod.buildAttentionItems({
    nodes: [
      { id: 34, name: 'HY2-ok', is_template: true, config_health: { has_errors: false, issues: [] } },
      { id: 36, name: 'HY2-broken', is_template: true, config_health: { has_errors: true, issues: [
        { severity: 'warning', message: '占位' }, { severity: 'error', message: '缺少证书域名' },
      ] } },
    ],
  })
  assert.equal(items.length, 1)
  assert.equal(items[0].severity, 'error')
  assert.match(items[0].title, /模板 HY2-broken（#36）配置有 1 项错误/)
  assert.equal(items[0].detail, '缺少证书域名')
  assert.equal(items[0].to, '/nodes')
})

test('unresolved consistency findings and stale bound SNI are surfaced', () => {
  const items = mod.buildAttentionItems({
    unresolvedConsistency: 3,
    sniEntries: [
      { id: 1, domain: 'bound-ok.example', bound_node_id: 8, qualification_status: 'qualified' },
      { id: 2, domain: 'stale.example', bound_node_id: 9, qualification_status: 'unqualified' },
      { id: 3, domain: 'free.example', bound_node_id: null, qualification_status: 'unqualified' },
    ],
  })
  assert.deepEqual(items.map((item) => item.key), ['consistency', 'sni:2'])
  assert.match(items[0].title, /3 项未处理/)
  // An unbound entry is a candidate, not a problem worth interrupting the user.
  assert.equal(items.some((item) => item.key === 'sni:3'), false)
})

test('a healthy deployment produces an empty list', () => {
  assert.deepEqual(mod.buildAttentionItems({
    instances: [instance({ monitor_status: 'healthy' })],
    trafficRows: [{ region: 'us-east-1', name: 'a', total_gb: 1, limit_gb: 1024, over_limit: false }],
    nodes: [{ id: 1, name: 'n', config_health: { has_errors: false, issues: [] } }],
    unresolvedConsistency: 0,
    sniEntries: [],
  }), [])
})
