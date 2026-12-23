import { readFileSync, writeFileSync } from 'node:fs'
let src = readFileSync('dist/index.js','utf8')
function edit(old, next, count=1) {
  if (src.split(old).length !== count+1) throw Error('Review ctyun bundle hook: '+old)
  src = src.split(old).join(next)
}
if (src.split('fetch(').length !== 2) throw Error('Review cloud transport')
const hook = 'Q.addHook("preHandler",ti);'
edit(hook,`
if (process.env.NK_BRIDGE) {
  Q.addHook('preHandler', async (req,reply)=>{
    if (req.url==='/api/health') return
    if (req.headers['x-nk-bridge']!==process.env.NK_BRIDGE) return reply.code(403).send({message:'仅限 NodeKeeper'})
    const [u]=await S\`SELECT * FROM users WHERE id=1\`
    if (!u || u.phone!==process.env.INIT_ACCOUNT) return reply.code(403).send({message:'管理员绑定不匹配'})
    req.user={id:1,phone:u.phone,level:u.level,createdAt:V(u.created_at),lastLoginAt:V(u.last_login_at),
      agreedVersion:u.agreed_version,features:vt(u),sessionId:'nodekeeper'}
  })
} else Q.addHook("preHandler",ti);

if (process.env.CTYUN_OFFLINE !== 'false') {
  Q.addHook('preHandler', async (req, reply) => {
    if (req.method === 'GET' && req.url.startsWith('/api/cloud/accounts/')) {
      return reply.code(403).send({message:'隔离演练已关闭云端查询'})
    }
  })
}
`)
edit('await Zn();','await Zn();const nkSend=await installProxy(Q,S,We,G,C,F.adminPhones);')
edit('e.get("/state",async r=>Lr(C(r).id)),','e.get("/state",async r=>Lr(C(r).id)),e.get("/credentials/:id",async (r,reply)=>{if(!process.env.NK_BRIDGE)return reply.code(403).send({message:"仅限 NodeKeeper"});reply.header("Cache-Control","no-store");const row=await St(C(r).id,r.params.id);return G(row.credentials_enc)}),')
edit('fetch(e.url,','nkSend(e.scope,e.url,')
edit('await cr({method:n','await cr({scope:e.nkAccount,method:n')
// Carry the account on the in-memory credentials object, including scheduler calls.
edit('SELECT credentials_enc FROM cloud_accounts','SELECT id,credentials_enc FROM cloud_accounts')
for (const k of ['e','n','r','p','w','s']) edit('G('+k+'.credentials_enc)','nkCredentials('+k+')',k==='r'?2:1)
edit('G((await J(e,m)).credentials_enc)','nkCredentials(await J(e,m))',2)
edit('wt(r.provider,n.credentials)','wt(r.provider,{...n.credentials,nkAccount:r.id})')
if (src.split('.credentials_enc)').length !== 2) throw Error('Unmapped account access')
// A lost response can mean the order was accepted. Never replay a create on transport error.
edit('if(i instanceof v&&i.code==="Network"&&!n){n=!0,await re(3e3);continue}', 'if(i instanceof v&&i.code==="Network")throw i;')
writeFileSync('dist/runtime.js',`import { installProxy } from '../proxy.mjs'
function nkCredentials(row){return {...G(row.credentials_enc),nkAccount:row.id}}
` + src)
