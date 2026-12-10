import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/pageCache.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 } })
const { readPageCache, writePageCache, clearPageCache, PAGE_CACHE_MAX_AGE } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const makeStorage = () => {
  const entries = new Map()
  return { get length() { return entries.size }, key: (i) => [...entries.keys()][i] ?? null,
    getItem: (k) => entries.get(k) ?? null, setItem: (k, v) => entries.set(k, v), removeItem: (k) => entries.delete(k) }
}
const setup = () => { const sessionStorage = makeStorage(); global.window = { sessionStorage }; return sessionStorage }

test('cached snapshots survive remounts, preserve valid empty results, and separate users/resources', () => {
  setup()
  writePageCache(1, 'instances', [{ name: 'SG18' }])
  writePageCache(1, 'credentials', [])
  assert.deepEqual(readPageCache(1, 'instances').value, [{ name: 'SG18' }])
  assert.deepEqual(readPageCache(1, 'credentials').value, [])
  assert.equal(readPageCache(2, 'instances'), null)
  assert.equal(readPageCache(undefined, 'instances'), null)
})

test('new snapshots including empty results replace prior results', () => {
  setup(); writePageCache(1, 'instances', [{ name: 'old' }]); writePageCache(1, 'instances', [])
  assert.deepEqual(readPageCache(1, 'instances').value, [])
})

test('expired, malformed and future snapshots are not displayed', () => {
  const session = setup(); writePageCache(1, 'instances', [])
  const k = session.key(0)
  for (const value of ['{bad', 'null', '{}', JSON.stringify({ value: [], savedAt: Date.now() - PAGE_CACHE_MAX_AGE - 1000 }), JSON.stringify({ value: [], savedAt: Date.now() + 120000 })]) {
    session.setItem(k, value); assert.equal(readPageCache(1, 'instances'), null)
  }
})

test('logout clears cached server and billing data without touching unrelated session settings', () => {
  const session = setup(); session.setItem('unrelated', 'keep')
  writePageCache(1, 'instances', []); writePageCache(1, 'billing-snapshots', [{ balance: 12 }]); writePageCache(2, 'instances', [])
  clearPageCache()
  assert.equal(session.length, 1); assert.equal(session.getItem('unrelated'), 'keep')
})

test('storage denial and quota errors do not prevent normal rendering or updates', () => {
  global.window = { get sessionStorage() { throw new Error('disabled') } }
  assert.equal(readPageCache(1, 'instances'), null)
  assert.doesNotThrow(() => writePageCache(1, 'instances', []))
  assert.doesNotThrow(() => clearPageCache())
  global.window = { sessionStorage: { setItem() { throw new Error('quota') } } }
  assert.doesNotThrow(() => writePageCache(1, 'instances', []))
})


test('display caches exclude boot scripts, custom variables and private panel settings', () => {
  setup()
  writePageCache(1, 'instances', [{ name: 'server', startup_script: 'secret command', startup_variables: { TOKEN: 'secret' }, startup_script_source: 'instance' }])
  assert.deepEqual(readPageCache(1, 'instances').value, [{ name: 'server', startup_script_source: 'instance' }])
  writePageCache(1, 'panel-nodes', [{ id: 1, name: 'node', host: '192.0.2.1', tls_settings: { private_key: 'secret' }, server_token: 'secret' }])
  assert.deepEqual(readPageCache(1, 'panel-nodes').value, [{ id: 1, name: 'node', host: '192.0.2.1' }])
})

test('older cache schemas are cleared when loading a current snapshot', () => {
  const session = setup()
  session.setItem('nodekeeper:page-cache:v1:1:instances', 'old snapshot')
  writePageCache(1, 'instances', [])
  assert.deepEqual(readPageCache(1, 'instances').value, [])
  assert.equal(session.getItem('nodekeeper:page-cache:v1:1:instances'), null)
})
