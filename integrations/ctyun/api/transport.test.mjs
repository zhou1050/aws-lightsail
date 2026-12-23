import test from 'node:test'
import assert from 'node:assert/strict'
import net from 'node:net'
import { Policy,endpoint,reason } from './routes.mjs'
const hostURL='https://mock.ctapi.ctyun.cn/'
const primary='socks5://127.0.0.1:1080'
const backup='socks5://127.0.0.1:1081'
const noop=()=>{}
test('offline, empty policy and invalid targets fail closed', async () => {
  await assert.rejects(new Policy({mode:'direct'},noop,true).run(hostURL,{}))
  const p=new Policy({mode:'strict'},noop,false)
  await assert.rejects(p.run('https://example.org',{}))
  await assert.rejects(p.run(hostURL,{}))
  await assert.rejects(endpoint(primary,true))
  await assert.rejects(endpoint('socks5://internal.invalid:1080',false,async()=>({address:'10.0.0.2'})))
  await assert.rejects(endpoint('http://example.org',true))
  assert.equal(reason({cause:{code:'UND_ERR_SOCKS5_AUTH_FAILED'}}),'SOCKS5 认证失败')
})
test('strict mode switches only future requests, never replays POST', async () => {
  const calls=[]
  const p=new Policy({mode:'strict',primary,backup},noop,false, async (_,opts)=>{
    if(opts.method==='HEAD') return {}
    calls.push(opts.dispatcher)
    if(calls.length===1)throw Error('ECONNREFUSED')
    return 'ok'
  })
  await assert.rejects(p.run(hostURL,{method:'POST'}),/拒绝/)
  assert.equal(calls.length,1)
  assert.equal(await p.run(hostURL,{method:'GET'}),'ok')
  assert.equal(calls[0],p.lines[0].dispatcher)
  assert.equal(calls[1],p.lines[1].dispatcher)
  p.close()
})
test('prefer falls back, alarm once after three failures, recovers', async () => {
  const alerts=[]
  let down=true
  const p=new Policy({mode:'prefer',primary},m=>alerts.push(m),false, async (_,opts)=>{
    if(opts.dispatcher && down)throw Error('timeout')
    return {}
  })
  for(let i=0;i<4;i++)await p.probe()
  assert.equal(p.snapshot().current,'直连')
  assert.equal(alerts.filter(m=>m.includes('连续三次')).length,1)
  down=false
  await p.probe()
  assert.equal(p.snapshot().current,'主代理')
  assert.equal(alerts.filter(m=>m.includes('恢复')).length,1)
  p.close()
})
test('strict probes never send direct and untrusted errors are redacted',async()=>{
  const p=new Policy({mode:'strict',primary,backup},noop,false,async (_,opts)=>{
    assert.ok(opts.dispatcher)
    throw Error('secret')
  })
  await p.probe()
  assert.equal(p.snapshot().current,'暂停')
  assert.ok(!JSON.stringify(p.snapshot()).includes('secret'))
  p.close()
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
  const p=new Policy({mode:'strict',primary:'socks5://127.0.0.1:'+server.address().port},noop,false)
  p.lines[0].ok=true
  t.after(()=>p.close())
  await assert.rejects(p.run('https://'+host,{signal:AbortSignal.timeout(3000)}))
  assert.ok(tls)
})

test('healthy primary never triggers direct probes; IP check uses the active proxy',async()=>{
  const seen=[]
  const p=new Policy({mode:'prefer',primary},noop,false,async (_,opts)=>{
    seen.push(opts.dispatcher)
    return {ok:true,text:async()=> '192.0.2.1'}
  })
  await p.probe()
  assert.equal((await p.exitIP()).ip,'192.0.2.1')
  assert.deepEqual(seen,[p.lines[0].dispatcher,p.lines[0].dispatcher])
  p.close()
})
test('simultaneous requests share a single probe when offline upstream', async()=>{
  let calls=0
  const p=new Policy({mode:'strict',primary},noop,false,async ()=>{calls++;throw Error('timeout')})
  await Promise.all(Array.from({length:10},()=>assert.rejects(p.run(hostURL,{}))))
  await assert.rejects(p.run(hostURL,{}))
  assert.equal(calls,1)
  p.close()
})

test('mock SOCKS5 auth rejection appears without credentials',async t=>{
  const server=net.createServer(socket=>{
    socket.on('error',()=>{})
    socket.once('data',()=>{
      socket.write(Buffer.from([5,2]))
      socket.once('data',()=>socket.end(Buffer.from([1,1])))
    })
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  const p=new Policy({mode:'strict',primary:'socks5://demo:secret@127.0.0.1:'+server.address().port},noop,false)
  t.after(()=>p.close())
  await p.probe()
  assert.equal(p.snapshot().lines[0].error,'SOCKS5 认证失败')
  assert.ok(!JSON.stringify(p.snapshot()).includes('secret'))
})
