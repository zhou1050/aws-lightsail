import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/trafficCycle.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText
const { trafficCycle } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
test('year end resets at UTC midnight and Beijing 08:00', () => {
  const cycle = trafficCycle(new Date('2026-12-08T08:00:00+08:00'))
  assert.equal(cycle.month, '2026-12')
  assert.equal(cycle.resetIso, '2027-01-01T00:00:00.000Z')
  assert.equal(cycle.resetBeijing, '2027-01-01 08:00')
})
test('Beijing midnight does not prematurely change UTC month', () => {
  assert.equal(trafficCycle(new Date('2027-01-01T07:59:59+08:00')).month, '2026-12')
  assert.equal(trafficCycle(new Date('2027-01-01T08:00:00+08:00')).month, '2027-01')
  assert.equal(trafficCycle(new Date('2027-01-01T08:00:00+08:00')).resetBeijing, '2027-02-01 08:00')
})
test('leap February and countdown use actual month length', () => {
  const cycle = trafficCycle(new Date('2028-02-28T00:00:00Z'))
  assert.equal(cycle.resetIso, '2028-03-01T00:00:00.000Z')
  assert.equal(cycle.remainingHours, 48)
})
