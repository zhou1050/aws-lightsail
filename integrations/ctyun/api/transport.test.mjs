import test from 'node:test'
import assert from 'node:assert/strict'
import net from 'node:net'
import { cloudFetch } from './transport.mjs'

test('closed by default in rehearsal, validate proxy and destinations', () => {
  assert.throws(() => cloudFetch('http://proxy.invalid:1080'), /Invalid/)
  assert.throws(() => cloudFetch('',true)('https://ctecs-global.ctapi.ctyun.cn'), /blocked/)
  assert.throws(() => cloudFetch('')('https://example.org'), /blocked/)
})

test('SOCKS5 sends domain and port, TLS starts inside tunnel and fails closed', async t => {
  const host = 'mock.ctapi.ctyun.cn'
  let tls = false
  const server = net.createServer(socket => {
    socket.on('error', () => {})
    socket.once('data', hello => {
      assert.equal(hello[0],5)
      socket.write(Buffer.from([5,0]))
      socket.once('data', connect => {
        assert.equal(connect[3],3)
        assert.equal(connect.subarray(5,-2).toString(),host)
        assert.equal(connect.readUInt16BE(connect.length-2),443)
        socket.write(Buffer.from([5,0,0,1,127,0,0,1,0,80]))
        socket.once('data', bytes => {tls=bytes[0]===22;socket.destroy()})
      })
    })
  })
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve))
  t.after(() => server.close())
  const request=cloudFetch('socks5://127.0.0.1:'+server.address().port)
  await assert.rejects(request('https://'+host,{signal:AbortSignal.timeout(3000)}))
  assert.ok(tls)
})
