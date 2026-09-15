import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/instanceDomain.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

test('valid single and multi-level subdomains pass and are lowercased', () => {
  for (const value of ['hk1', 'HK1', 'edge.hk-1', 'a1.b2.c3']) assert.equal(mod.subdomainError(value, 'example.com'), null)
  assert.equal(mod.buildTargetHostname(' HK1.Edge ', 'Example.com.'), 'hk1.edge.example.com')
})

test('empty, @, wildcard, dots, bad characters and overlong names are rejected', () => {
  assert.equal(mod.subdomainError('', 'example.com'), '请输入子域名')
  assert.equal(mod.subdomainError('   ', 'example.com'), '请输入子域名')
  assert.equal(mod.subdomainError('.hk1', 'example.com'), '子域名不能以点开头或结尾')
  assert.equal(mod.subdomainError('hk1.', 'example.com'), '子域名不能以点开头或结尾')
  for (const value of ['@', '*', '*.hk', 'hk_1', '-hk', 'hk-', 'hk..1', '香港']) {
    assert.match(mod.subdomainError(value, 'example.com'), /只能包含字母、数字和连字符/)
  }
  assert.match(mod.subdomainError('a'.repeat(64), 'example.com'), /只能包含/)
  const longSub = Array.from({ length: 5 }, () => 'a'.repeat(60)).join('.')
  assert.equal(mod.subdomainError(longSub, 'example.com'), '完整域名不能超过 253 个字符')
})

test('typing the full hostname asks for only the subdomain part', () => {
  assert.equal(mod.subdomainError('hk1.example.com', 'example.com'), '只填子域名部分，不要带主域名')
  assert.equal(mod.subdomainError('example.com', 'example.com'), '只填子域名部分，不要带主域名')
  assert.equal(mod.subdomainError('hk1.example.org', 'example.com'), null)
})

test('recordFqdn matches backend dnsmgr._fqdn for @, relative and already-qualified names', () => {
  assert.equal(mod.recordFqdn('example.com', '@'), 'example.com')
  assert.equal(mod.recordFqdn('example.com', ''), 'example.com')
  assert.equal(mod.recordFqdn('example.com', 'hk1'), 'hk1.example.com')
  assert.equal(mod.recordFqdn('example.com', 'hk1.example.com.'), 'hk1.example.com')
  assert.equal(mod.recordFqdn('Example.COM.', 'HK1'), 'hk1.example.com')
})

test('matchingARecords only matches A records with the same hostname', () => {
  const records = [
    { RecordId: 1, Name: 'hk1', Type: 'A', Value: '198.51.100.7' },
    { RecordId: 2, Name: 'hk1.example.com', Type: 'a', Value: ['198.51.100.8', '198.51.100.9'] },
    { RecordId: 3, Name: 'hk1', Type: 'AAAA', Value: '2001:db8::1' },
    { RecordId: 4, Name: 'hk1', Type: 'CNAME', Value: 'other.example.com' },
    { RecordId: 5, Name: 'hk2', Type: 'A', Value: '198.51.100.10' },
  ]
  const found = mod.matchingARecords('example.com', records, 'HK1.example.com')
  assert.deepEqual(found.map((record) => record.RecordId), [1, 2])
  assert.deepEqual(found.map(mod.recordValueText), ['198.51.100.7', '198.51.100.8, 198.51.100.9'])
  assert.deepEqual(mod.matchingARecords('example.com', records, 'new.example.com'), [])
})

test('splitManagedHostname picks the longest managed suffix and rejects apex or unmanaged hosts', () => {
  const domains = [{ id: 1, name: 'example.com' }, { id: 2, name: 'cdn.example.com' }, { id: 3, name: 'Other.NET.' }]
  assert.deepEqual(mod.splitManagedHostname('hk1.example.com', domains), { domainId: 1, subdomain: 'hk1' })
  assert.deepEqual(mod.splitManagedHostname('edge.hk.CDN.example.com.', domains), { domainId: 2, subdomain: 'edge.hk' })
  assert.deepEqual(mod.splitManagedHostname('a.other.net', domains), { domainId: 3, subdomain: 'a' })
  assert.equal(mod.splitManagedHostname('example.com', domains), null)
  assert.equal(mod.splitManagedHostname('hk1.unmanaged.org', domains), null)
  assert.equal(mod.splitManagedHostname('203.0.113.9', domains), null)
  assert.equal(mod.splitManagedHostname('', domains), null)
})
