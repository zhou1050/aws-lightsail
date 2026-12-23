import { readFileSync, writeFileSync } from 'node:fs'
const src = readFileSync('dist/index.js','utf8')
if (src.split('fetch(').length !== 2 || !src.includes('fetch(e.url,')) throw Error('Review cloud transport')
writeFileSync('dist/runtime.js',`import { cloudFetch } from '../transport.mjs'
const nkCloudFetch = cloudFetch(process.env.CTYUN_SOCKS5, process.env.CTYUN_OFFLINE !== 'false')
` + src.replace('fetch(e.url,','nkCloudFetch(e.url,'))
