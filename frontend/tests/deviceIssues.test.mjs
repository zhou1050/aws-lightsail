import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const transpile = async (path) => ts.transpileModule(await readFile(new URL(path, import.meta.url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText
const status = await transpile('../src/utils/status.ts')
const source = (await transpile('../src/utils/deviceIssues.ts')).replace(/import\s*\{[^}]*\}\s*from\s*'\.\/status'/, status.replace(/export /g, ''))
const { deviceIssues } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`)

test('login and monitoring failures on the same device retain both reasons', () => {
  assert.deepEqual(deviceIssues({ login_status: 'abnormal', login_message: '认证失败', monitor_status: 'blocked', monitor_message: '探测超时' }), ['登录异常：认证失败', '连接失败：探测超时'])
})
test('suspect monitoring is visible while normal UDP and untested devices are excluded', () => {
  for (const monitor_status of ['suspect', 'signal_mismatch', 'panel_unknown', 'probe_unknown', 'needs_confirmation', 'external_alert', 'service_down', 'panel_down', 'error']) assert.equal(deviceIssues({ monitor_status }).length, 1)
  for (const monitor_status of ['healthy', 'panel_only', 'disabled', 'unknown', 'cooldown', 'busy', 'dns_propagating']) assert.deepEqual(deviceIssues({ monitor_status }), [])
  for (const login_status of ['healthy', 'unchecked', 'unavailable', 'stale']) assert.deepEqual(deviceIssues({ login_status }), [])
  assert.deepEqual(deviceIssues({}), [])
})
