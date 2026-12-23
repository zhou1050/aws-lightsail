import { readFileSync, writeFileSync } from 'node:fs'
const src = readFileSync('dist/index.js','utf8')
if (src.split('fetch(').length !== 2 || !src.includes('fetch(e.url,')) throw Error('Review cloud transport')
const hook = 'Q.addHook("preHandler",ti);'
if (src.split(hook).length !== 2) throw Error('Review API hooks')
const guard = `
if (process.env.CTYUN_OFFLINE !== 'false') {
  Q.addHook('preHandler', async (req, reply) => {
    if (req.method === 'GET' && req.url.startsWith('/api/cloud/accounts/')) {
      return reply.code(403).send({message:'隔离演练已关闭云端查询'})
    }
  })
}
`
writeFileSync('dist/runtime.js',`import { cloudFetch } from '../transport.mjs'
const nkCloudFetch = cloudFetch(process.env.CTYUN_SOCKS5, process.env.CTYUN_OFFLINE !== 'false')
` + src.replace(hook,hook + guard).replace('fetch(e.url,','nkCloudFetch(e.url,'))
