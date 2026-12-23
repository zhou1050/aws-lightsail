import { Policy, endpoint } from './routes.mjs'

export async function installProxy(app, db, encrypt, decrypt, user, admins) {
  const offline = process.env.CTYUN_OFFLINE !== 'false'
  const hook = process.env.CTYUN_ALERT_WEBHOOK
  const routes = new Map()
  const configs = new Map()
  const events = []
  let sequence = 0
  await db`CREATE TABLE IF NOT EXISTS nk_proxy (scope text PRIMARY KEY, config text NOT NULL)`
  function alert(scope, message) {
    const event = {scope, message, time:Date.now(), id:++sequence}
    events.unshift(event)
    events.splice(100)
    if (!offline && hook?.startsWith('https://')) {
      event.delivery = '发送中'
      fetch(hook,{method:'POST', redirect:'error', signal:AbortSignal.timeout(7000),
        headers:{'Content-Type':'application/json'},body:JSON.stringify({scope,message,time:event.time})})
        .then(async r => {event.delivery = r.ok?'已送达':'推送失败'; await r.body?.cancel()})
        .catch(()=>{event.delivery = '推送失败'})
    }
  }
  function create(scope,config) {
    const policy = new Policy(config,msg=>{if (!policy.closed) alert(scope,msg)},offline)
    policy.config = config
    return policy
  }
  function replace(scope, policy) {
    routes.get(scope)?.close()
    if (!policy) { configs.delete(scope); return routes.delete(scope) }
    configs.set(scope,policy.config)
    routes.set(scope,policy)
    void policy.probe()
  }
  const legacy = process.env.CTYUN_SOCKS5
  await db`DELETE FROM nk_proxy WHERE scope <> '*' AND NOT EXISTS (SELECT 1 FROM cloud_accounts WHERE id=nk_proxy.scope)`
  const rows = await db`SELECT scope,config FROM nk_proxy`
  if (!rows.some(row => row.scope === '*')) replace('*',create('*',{mode:'strict',primary:legacy}))
  for (const row of rows) replace(row.scope, create(row.scope,decrypt(row.config)))
  app.addHook('onResponse', async (req,res) => {
    if (req.method !== 'DELETE' || res.statusCode >= 300 || req.routeOptions.url !== '/api/cloud/accounts/:id') return
    const id = req.params.id
    if (id !== '*' && routes.has(id)) {
      replace(id,null)
      await db`DELETE FROM nk_proxy WHERE scope=${id}`
    }
  })
  const timer = setInterval(() => {
    for (const policy of routes.values()) void policy.probe()
  },60000)
  timer.unref()
  app.addHook('onClose',async()=>{clearInterval(timer);for(const p of routes.values())p.close()})
  let saving = false
  app.register(async api => {
    api.addHook('preHandler',async (req,res)=>{
      res.header('Cache-Control','no-store')
      if (!admins.has(user(req).phone)) return res.code(403).send({message:'仅开机程序管理员可配置'})
    })
    api.get('/proxy-config',async req=>{
      if (!process.env.NK_BRIDGE) return {}
      const accounts=await db`SELECT id FROM cloud_accounts WHERE user_id=${user(req).id}`
      return Object.fromEntries(['*',...accounts.map(a=>a.id)].filter(id=>routes.has(id)).map(id=>[id,configs.get(id)]))
    })
    api.get('/proxy',async req=>{
      const accounts = await db`SELECT id,name,remark FROM cloud_accounts WHERE user_id = ${user(req).id} AND provider='ctyun' ORDER BY name`
      const allowed = new Set(['*',...accounts.map(a=>a.id)])
      return {accounts,offline,webhook:!!hook?.startsWith('https://') && !offline,
        routes:Object.fromEntries([...routes].filter(([id])=>allowed.has(id)).map(([id,p])=>[id,p.snapshot()])),
        events:events.filter(e=>allowed.has(e.scope)).slice(0,20)}
    })
    api.post('/proxy',async (req,res)=>{
      const {scope,mode,primary,backup,action,allowDirect} = req.body || {}
      const fail = message=>res.code(400).send({message})
      if (typeof scope !== 'string' || (scope !== '*' && !(await db`SELECT id FROM cloud_accounts WHERE user_id=${user(req).id} AND id=${scope} AND provider='ctyun'`).length)) return fail('账号不存在')
      if (action === 'ip') {
        if (offline) return fail('隔离演练禁止公网探测')
        try {return await (routes.get(scope)||routes.get('*')).exitIP()}
        catch {return fail('出口查询失败，请先检测线路')}
      }
      if (action === 'check') {
        if (offline) return fail('隔离演练禁止公网探测')
        const route = routes.get(scope) || routes.get('*')
        await route.probe()
        return route.snapshot()
      }
      if (saving) return res.code(409).send({message:'正在更新，请稍后重试'})
      if (action !== 'save' || !['strict','prefer','direct','inherit'].includes(mode)) return fail('策略无效')
      saving = true
      try {
        if (mode === 'inherit') {
          if (scope === '*') return fail('默认策略不可继承')
          if (routes.get('*').mode !== 'strict' && allowDirect !== true) return fail('默认策略允许直连，请确认')
          await db`DELETE FROM nk_proxy WHERE scope=${scope}`
          replace(scope,null)
          return {ok:true}
        }
        if (mode !== 'strict' && allowDirect !== true) return fail('请明确确认允许直连')
        const config = {mode}
        if (mode !== 'direct') {
          if (typeof primary !== 'string' || !primary || (backup && typeof backup !== 'string')) return fail('请填写主代理')
          try {
            config.primary = await endpoint(primary,offline)
            config.backup = await endpoint(backup,offline)
          } catch (e) { return fail(e.code?'域名解析失败':e.message) }
          if (config.primary === config.backup) return fail('主备代理不能相同')
        }
        const route = create(scope,config)
        try {
          await db`INSERT INTO nk_proxy(scope,config) VALUES (${scope},${encrypt(config)})
            ON CONFLICT(scope) DO UPDATE SET config=excluded.config`
        } catch {route.close(); return res.code(500).send({message:'配置保存失败'})}
        replace(scope,route)
        return {ok:true}
      } finally {saving=false}
    })
  },{prefix:'/api/nk'})
  return (scope,url,options)=>(routes.get(scope)||routes.get('*')).run(url,options)
}
