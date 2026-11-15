import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/batchCreate.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
})
const { batchNames, runBatch } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

test('names a Singapore batch of 30 from the chosen starting number', () => {
  const names = batchNames('sg', 6, 30)
  assert.equal(names.length, 30)
  assert.equal(names[0], 'sg06')
  assert.equal(names.at(-1), 'sg35')
  assert.equal(new Set(names).size, 30)
  assert.deepEqual(batchNames('sg-', 98, 4), ['sg-98', 'sg-99', 'sg-100', 'sg-101'])
  assert.deepEqual(batchNames('invalid prefix', 1, 30), [])
  assert.deepEqual(batchNames('a'.repeat(63), 1, 30), [])
  assert.deepEqual(batchNames('sg', 1, 51), [])
})

test('limits concurrency, keeps per-instance results, and continues after a failure', async () => {
  const names = batchNames('sg', 6, 30)
  const results = []
  let active = 0
  let peak = 0
  await runBatch(names, async (name) => {
    active++
    peak = Math.max(peak, active)
    await Promise.resolve()
    active--
    if (name === 'sg07') throw new Error('AWS quota')
    return name
  }, (index, result) => { results[index] = result })

  assert.equal(peak, 3)
  assert.equal(results.length, 30)
  assert.equal(results[1].status, 'rejected')
  assert.deepEqual(results.filter(({ status }) => status === 'fulfilled').map(({ value }) => value),
    names.filter((name) => name !== 'sg07'))
})
