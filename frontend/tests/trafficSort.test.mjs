import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/trafficSort.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
})
const { sortTraffic, trafficMetrics } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const row = (name, used, limit) => ({ name, monthly_limit_gb: limit, traffic: { total_gb: used } })
const names = (rows) => rows.map((r) => r.name)

test('used traffic sorts in both directions and zero is valid', () => {
  const rows = [row('empty', undefined, 100), row('zero', 0, 100), row('high', 99, 100), row('low', 4, 100)]
  assert.deepEqual(names(sortTraffic(rows, 'used_desc')), ['high', 'low', 'zero', 'empty'])
  assert.deepEqual(names(sortTraffic(rows, 'used_asc')), ['zero', 'low', 'high', 'empty'])
})

test('remaining traffic puts over-limit and near-limit instances before others', () => {
  const rows = [row('unknown', undefined, 100), row('unlimited', 90, null), row('near', 98, 100), row('over', 110, 100), row('room', 300, 1000)]
  assert.deepEqual(names(sortTraffic(rows, 'remaining_asc')), ['over', 'near', 'room', 'unknown', 'unlimited'])
})

test('usage ratio compares different limits and supports values above 100 percent', () => {
  const rows = [row('large', 500, 1000), row('near', 95, 100), row('over', 120, 100), row('zero', 0, 100)]
  assert.deepEqual(names(sortTraffic(rows, 'ratio_desc')), ['over', 'near', 'large', 'zero'])
  assert.equal(trafficMetrics(rows[2]).ratio, 1.2)
})

test('configured threshold wins over traffic fallback and invalid data stays unknown', () => {
  const r = row('server', 90, 100)
  r.traffic.limit_gb = 1000
  assert.equal(trafficMetrics(r).remaining, 10)
  r.monthly_limit_gb = null
  assert.equal(trafficMetrics(r).remaining, 910)
  for (const invalid of [0, -1, Infinity, NaN]) {
    assert.equal(trafficMetrics(row('bad', 20, invalid)).remaining, null)
  }
  for (const invalid of [undefined, null, -1, Infinity, NaN]) {
    assert.equal(trafficMetrics(row('bad', invalid, 100)).used, null)
  }
})

test('sorting preserves input order for ties and does not mutate source', () => {
  const rows = [row('a', 50, 100), row('b', 50, 100), row('c', 90, 100)]
  assert.deepEqual(names(sortTraffic(rows, 'used_desc')), ['c', 'a', 'b'])
  assert.deepEqual(names(rows), ['a', 'b', 'c'])
  assert.equal(sortTraffic(rows, 'default'), rows)
})

test('sorting covers every page rather than only the first 50 rows', () => {
  const rows = Array.from({ length: 110 }, (_, i) => row(String(i), i, 1000))
  assert.equal(sortTraffic(rows, 'used_desc')[0].name, '109')
  assert.equal(sortTraffic(rows, 'used_desc').length, 110)
})

test('allocation ratio sorting uses AWS allocation, preserves zero and puts unknown last', () => {
  const rows = [
    { ...row('unknown', 5, 1000), monthly_transfer_gb: 0 },
    { ...row('over', 120, 1000), monthly_transfer_gb: 100 },
    { ...row('zero', 0, 1000), monthly_transfer_gb: 512 },
    { ...row('near', 900, 1000), monthly_transfer_gb: 1024 },
  ]
  assert.deepEqual(names(sortTraffic(rows, 'allocation_ratio_desc')), ['over', 'near', 'zero', 'unknown'])
  assert.equal(trafficMetrics(rows[1]).ratio, .12)
  assert.equal(trafficMetrics(rows[1]).allocationRatio, 1.2)
})
