import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/nodeSni.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const { sniOptions, fillSni, saveNodeWithSni, sniLabel, filterSniOption, sniEntryOption } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const entry = { id: 3, domain: 'user-provided.invalid', qualified: true, bound_node_id: null }
const payload = { name: 'test', host: '192.0.2.1', port: 443, protocol: 'vless', tls: 2, tls_settings: { short_id: 'preserved' } }

test('only qualified SNI appears; other node occupancy is disabled and named', () => {
  const options = sniOptions([entry, { ...entry, id: 4, qualified: false },
    { ...entry, id: 5, bound_node_type: 'v2node', bound_node_id: 8 },
    { ...entry, id: 6, bound_node_type: 'v2node', bound_node_id: 9 }],
  [{ id: 8, name: 'owner' }], 9)
  assert.equal(options.length, 3)
  assert.equal(options[1].disabled, true)
  assert.match(options[1].label, /owner #8/)
  assert.equal(options[2].disabled, false)
})

test('selection fills singular server_name and dest, preserving other TLS settings', () => {
  assert.deepEqual(fillSni({ short_id: 'preserved' }, entry), {
    short_id: 'preserved', dest: entry.domain, server_name: entry.domain,
  })
})

test('editing saves first then calls existing SNI bind endpoint with exact selected node', async () => {
  const calls = []
  const api = { patch: async (...args) => calls.push(['patch', ...args]),
    post: async (...args) => { calls.push(['post', ...args]); return { data: {} } } }
  await saveNodeWithSni(api, payload, 9, entry, () => {})
  assert.equal(calls[0][1], '/integrations/xiaov2board/v2nodes/9')
  assert.equal(calls[0][2].tls_settings.dest, entry.domain)
  assert.deepEqual(calls[1], ['post', '/sni/3/bind', { node_id: 9, node_type: 'v2node', takeover: false }])
})

test('new node discovered by before/after identity and then bound', async () => {
  const newNode = { ...payload, id: 10, type: 'v2node' }
  let reads = 0
  const posts = []
  const remembered = []
  const api = { get: async () => ({ data: { nodes: reads++ ? [newNode] : [] } }),
    post: async (...args) => { posts.push(args); return { data: {} } } }
  await saveNodeWithSni(api, payload, undefined, entry, (node) => remembered.push(node))
  assert.deepEqual(remembered, [null, newNode])
  assert.equal(posts[1][0], '/sni/3/bind')
  assert.equal(posts[1][1].node_id, 10)
})

test('ambiguous new ID never binds and disables repeated creation', async () => {
  let reads = 0
  const posts = []
  const remembered = []
  const api = { get: async () => ({ data: { nodes: reads++ ? [10, 11].map((id) => ({ ...payload, id, type: 'v2node' })) : [] } }),
    post: async (...args) => { posts.push(args); return { data: {} } } }
  await assert.rejects(saveNodeWithSni(api, payload, undefined, entry, (node) => remembered.push(node)), /不要重复创建/)
  assert.equal(posts.length, 1)
  assert.deepEqual(remembered, [null])
})

test('unqualified or occupied SNI cannot save any node', async () => {
  const api = { patch: async () => { assert.fail('must not save') } }
  for (const invalid of [{ ...entry, qualified: false }, { ...entry, bound_node_id: 88, bound_node_type: 'v2node' }]) {
    await assert.rejects(saveNodeWithSni(api, payload, 9, invalid, () => {}))
  }
})

test('save failure never calls bind; bind failure reports partial success', async () => {
  await assert.rejects(saveNodeWithSni({ patch: async () => { throw new Error('save failed') },
    post: async () => { assert.fail('must not bind') } }, payload, 9, entry, () => {}), /save failed/)
  await assert.rejects(saveNodeWithSni({ patch: async () => {}, post: async () => {
    throw { response: { data: { detail: 'SNI 已被占用' } } }
  } }, payload, 9, entry, () => {}), /节点 #9 已保存，但 SNI 绑定失败：SNI 已被占用/)
})

test('manual values saved unchanged without SNI binding', async () => {
  let saved
  await saveNodeWithSni({ patch: async (_, value) => { saved = value },
    post: async () => { assert.fail('must not bind') } }, payload, 9, undefined, () => {})
  assert.deepEqual(saved, payload)
})

const noted = { ...entry, id: 21, domain: 'e27.co', note: '新加坡' }
const domestic = { ...entry, id: 22, domain: 'juejin.cn', note: '国内' }
const plain = { ...entry, id: 23, domain: 'Plain.Example', note: '  ' }
const occupiedJp = { ...entry, id: 24, domain: 'sourcing.hktdc.com', note: '日本', bound_node_type: 'v2node', bound_node_id: 8 }
const search = (options, keyword) => options.filter((option) => filterSniOption(keyword, option)).map((option) => option.label)

test('label shows note · domain when a note exists, otherwise only the domain', () => {
  assert.equal(sniLabel(noted), '新加坡 · e27.co')
  assert.equal(sniLabel({ ...entry, note: null }), entry.domain)
  assert.equal(sniLabel(plain), 'Plain.Example')
  assert.deepEqual(sniOptions([noted, plain], [], 9).map((option) => option.label), ['新加坡 · e27.co', 'Plain.Example'])
})

test('search matches note or domain case-insensitively, never the occupancy suffix', () => {
  const options = sniOptions([noted, domestic, plain, occupiedJp], [{ id: 8, name: 'V 香港 Plus' }], 9)
  assert.deepEqual(search(options, '新加坡'), ['新加坡 · e27.co'])
  assert.deepEqual(search(options, 'JUEJIN'), ['国内 · juejin.cn'])
  assert.deepEqual(search(options, 'plain.ex'), ['Plain.Example'])
  assert.deepEqual(search(options, '占用'), [])
  assert.equal(search(options, '  ').length, 4)
})

test('node edit keeps occupied SNI disabled with owner after the note prefix', () => {
  const [free, busy] = sniOptions([noted, occupiedJp], [{ id: 8, name: 'V 香港 Plus' }], 9)
  assert.equal(free.disabled, false)
  assert.equal(busy.disabled, true)
  assert.equal(busy.label, '日本 · sourcing.hktdc.com · 已被 V 香港 Plus #8 占用')
  assert.equal(sniOptions([occupiedJp], [{ id: 8, name: 'V 香港 Plus' }], 8)[0].disabled, false)
})

test('noted SNI still binds through the existing endpoint and fills domain, not label', async () => {
  const option = sniEntryOption(noted)
  assert.equal(option.value, noted.id)
  const calls = []
  const api = { patch: async (...args) => calls.push(['patch', ...args]),
    post: async (...args) => { calls.push(['post', ...args]); return { data: {} } } }
  await saveNodeWithSni(api, payload, 9, noted, () => {})
  assert.equal(calls[0][2].tls_settings.dest, 'e27.co')
  assert.equal(calls[0][2].tls_settings.server_name, 'e27.co')
  assert.equal(calls[0][2].tls_settings.server_names, undefined)
  assert.equal(calls[0][2].tls_settings.short_id, 'preserved')
  assert.deepEqual(calls[1], ['post', '/sni/21/bind', { node_id: 9, node_type: 'v2node', takeover: false }])
})
