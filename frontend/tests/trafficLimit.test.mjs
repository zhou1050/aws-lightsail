import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/trafficLimit.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText
const { limitSettings } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
test('percentage thresholds vary by allocation and preserve the chosen stop switch', () => {
  for (const [total, limit] of [[512, 460.8], [1024, 921.6], [3072, 2764.8]]) {
    const row = { monthly_transfer_gb: total, monthly_limit_gb: 1000 }
    assert.deepEqual(limitSettings(row, { limit_mode: 'percent', limit_percent: 90, auto_stop_on_limit: true }), { monthly_limit_gb: limit, auto_stop_on_limit: true })
    assert.equal(limitSettings(row, { limit_mode: 'percent', limit_percent: 90, auto_stop_on_limit: false }).auto_stop_on_limit, false)
    assert.equal(row.monthly_limit_gb, 1000)
  }
})
test('invalid allocation or percentage cannot generate a settings request', () => {
  for (const total of [null, undefined, 0, -1, NaN, Infinity]) assert.throws(() => limitSettings({ monthly_transfer_gb: total }, { limit_mode: 'percent', limit_percent: 90 }))
  for (const percent of [null, undefined, 0, -1, 101, NaN, Infinity]) assert.throws(() => limitSettings({ monthly_transfer_gb: 512 }, { limit_mode: 'percent', limit_percent: percent }))
})
test('fixed GB mode and percentage boundaries are explicit', () => {
  assert.deepEqual(limitSettings({}, { limit_mode: 'gb', monthly_limit_gb: 1000, auto_stop_on_limit: false }), { monthly_limit_gb: 1000, auto_stop_on_limit: false })
  assert.equal(limitSettings({ monthly_transfer_gb: 512 }, { limit_mode: 'percent', limit_percent: 100 }).monthly_limit_gb, 512)
  assert.equal(limitSettings({ monthly_transfer_gb: 512 }, { limit_mode: 'percent', limit_percent: 1 }).monthly_limit_gb, 5.12)
})
