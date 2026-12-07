import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/instanceFilters.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText
const { filterDevices, facetCounts, filterValue } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
const all = { credential: 'all', region: 'all', state: 'all', login: 'all', firewall: 'all', monitor: 'all', ip: 'all', system: 'all', hardware: 'all', search: '' }
const rows = [
  { name: 'same', credential_id: 1, region: 'jp', state: 'running', public_ip: '203.0.113.1', blueprint_id: 'debian', is_static_ip: true, firewall_all_open: true },
  { name: 'same', credential_id: 2, region: 'jp', state: 'stopped', public_ip: '203.0.113.2', blueprint_id: 'ubuntu', is_static_ip: false, firewall_all_open: false, login_status: 'abnormal' },
  { name: 'sg-host', credential_id: 2, region: 'sg', state: 'running', public_ip: null, note: 'Production', firewall_all_open: true, firewall_error: 'read failed' },
]
test('combined filters keep account identity for same-name devices', () => {
  assert.deepEqual(filterDevices(rows, { ...all, credential: '2', region: 'jp', state: 'stopped' }), [rows[1]])
  assert.deepEqual(filterDevices(rows, { ...all, credential: '1', login: 'abnormal' }), [])
})
test('facet counts follow other conditions but retain alternatives in own column', () => {
  const filters = { ...all, region: 'jp', state: 'running' }
  assert.deepEqual(Object.fromEntries(facetCounts(rows, filters, 'state')), { running: 1, stopped: 1 })
  assert.deepEqual(Object.fromEntries(facetCounts(rows, filters, 'credential')), { '1': 1 })
  assert.equal(filterDevices(rows, filters).length, 1)
})
test('search matches names, IP and notes without case or padding sensitivity', () => {
  assert.deepEqual(filterDevices(rows, { ...all, search: ' PRODUCTION ' }), [rows[2]])
  assert.deepEqual(filterDevices(rows, { ...all, search: '203.0.113.2' }), [rows[1]])
  assert.equal(facetCounts(rows, { ...all, search: 'same' }, 'state').get('stopped'), 1)
})
test('unchecked and missing states stay distinct from known error and IP types', () => {
  assert.equal(filterValue(rows[2], 'firewall'), 'error')
  assert.equal(filterValue(rows[2], 'ip'), 'none')
  assert.equal(filterValue(rows[2], 'system'), 'unknown')
  assert.equal(filterValue(rows[0], 'login'), 'unchecked')
  assert.equal(filterValue(rows[1], 'ip'), 'dynamic')
})

test('hardware filtering preserves fractional RAM and excludes unknown data', () => {
  const devices = [
    { ...rows[0], cpu_count: 2, ram_size_gb: .5 },
    { ...rows[1], cpu_count: 2, ram_size_gb: 1 },
    { ...rows[2], cpu_count: null, ram_size_gb: 1 },
    { ...rows[2], name: 'invalid', cpu_count: 2, ram_size_gb: NaN },
  ]
  assert.equal(filterValue(devices[0], 'hardware'), '2C0.5G')
  assert.deepEqual(filterDevices(devices, { ...all, hardware: '2C0.5G' }), [devices[0]])
  assert.deepEqual(filterDevices(devices, { ...all, hardware: 'unknown' }), devices.slice(2))
  assert.deepEqual(Object.fromEntries(facetCounts(devices, { ...all, region: 'jp', hardware: '2C1G' }, 'hardware')), { '2C0.5G': 1, '2C1G': 1 })
  assert.deepEqual(filterDevices(devices, { ...all, hardware: '2C1G', credential: '1' }), [])
})
