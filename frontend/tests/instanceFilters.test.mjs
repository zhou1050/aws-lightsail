import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/instanceFilters.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText
const { allocationUsage, filterDevices, facetCounts, filterValue } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
const all = { credential: 'all', region: 'all', state: 'all', login: 'all', firewall: 'all', monitor: 'all', ip: 'all', system: 'all', hardware: 'all', used: 'all', monthly: 'all', policy: 'all', search: '' }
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

test('allocation percentages use AWS total independently of manual stop thresholds', () => {
  for (const [used, status] of [[0, 'normal'], [79.99, 'normal'], [80, 'warning'], [94.99, 'warning'], [95, 'risk'], [99.99, 'risk'], [100, 'exceeded'], [120, 'exceeded']]) {
    const row = { monthly_transfer_gb: 100, monthly_limit_gb: 1000, auto_stop_on_limit: false, traffic: { total_gb: used } }
    assert.equal(allocationUsage(row).status, status)
    assert.equal(allocationUsage(row).ratio, used / 100)
    assert.equal(filterValue(row, 'policy'), 'alert')
    assert.equal(row.monthly_limit_gb, 1000)
    assert.equal(row.auto_stop_on_limit, false)
  }
  for (const total of [undefined, null, 0, -1, NaN, Infinity]) {
    assert.equal(allocationUsage({ monthly_transfer_gb: total, traffic: { total_gb: 0 } }).ratio, null)
    assert.equal(filterValue({ monthly_transfer_gb: total }, 'monthly'), 'unknown')
  }
  for (const used of [undefined, null, -1, NaN, Infinity]) {
    assert.equal(allocationUsage({ monthly_transfer_gb: 100, traffic: { total_gb: used } }).status, 'unknown')
  }
})
test('monthly total and policy facets combine and retain own alternatives', () => {
  const devices = [
    { ...rows[0], monthly_transfer_gb: 512, monthly_limit_gb: 1000, auto_stop_on_limit: true, traffic: { total_gb: 512 } },
    { ...rows[1], monthly_transfer_gb: 512, monthly_limit_gb: 1000, auto_stop_on_limit: false, traffic: { total_gb: 100 } },
    { ...rows[2], monthly_transfer_gb: 1024, monthly_limit_gb: 0, auto_stop_on_limit: true, traffic: { total_gb: 900 } },
  ]
  assert.equal(filterValue(devices[2], 'policy'), 'unset')
  const filters = { ...all, monthly: '512', used: 'exceeded', policy: 'stop' }
  assert.deepEqual(filterDevices(devices, filters), [devices[0]])
  assert.deepEqual(Object.fromEntries(facetCounts(devices, { ...all, monthly: '512', policy: 'stop' }, 'policy')), { stop: 1, alert: 1 })
  assert.deepEqual(Object.fromEntries(facetCounts(devices, { ...all, monthly: '512' }, 'monthly')), { '512': 2, '1024': 1 })
  assert.deepEqual(filterDevices(devices, all), devices)
})
