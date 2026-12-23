import { lookup } from 'node:dns/promises'
import { isIPv4 } from 'node:net'
import ipaddr from 'ipaddr.js'
import { Socks5ProxyAgent, fetch as send } from 'undici'

const target = 'https://ctecs-global.ctapi.ctyun.cn/'
export function reason(error) {
  const e = error.cause || error
  const kind = [e.name,e.code,e.message].join(' ')
  if (/auth|password/i.test(kind) && !/timeout/i.test(kind)) return 'SOCKS5 认证失败'
  if (/timeout|timedout|abort/i.test(kind)) return '连接超时'
  if (/refused/i.test(kind)) return '连接被拒绝'
  if (/ENOTFOUND|EAI_AGAIN/i.test(kind)) return 'DNS 解析失败'
  if (/cert|tls/i.test(kind)) return 'TLS 校验失败'
  return '网络或代理连接异常'
}

export async function endpoint(raw, offline, resolve = lookup) {
  if (!raw) return ''
  let u
  try {
    u = new URL(raw)
    if (u.protocol !== 'socks5:' || !u.port || +u.port < 1 || u.pathname || u.hash || u.search ||
        !u.hostname || !!u.username !== !!u.password || raw.length > 1024) throw Error()
    for (const part of [u.username,u.password]) if (Buffer.byteLength(decodeURIComponent(part)) > 255) throw Error()
  } catch { throw Error('请填写 socks5://[用户名:密码@]主机:端口') }
  if (!isIPv4(u.hostname)) {
    if (offline) throw Error('隔离环境请用公网 IPv4 格式的模拟地址')
    u.hostname = (await resolve(u.hostname,{family:4})).address
  }
  if (!isIPv4(u.hostname) || ipaddr.parse(u.hostname).range() !== 'unicast') throw Error('代理仅允许公网 IPv4')
  return u.href
}

export class Policy {
  constructor(config, notify, offline, request = send) {
    this.mode = config.mode
    this.notify = notify
    this.offline = offline
    this.request = request
    this.lines = []
    if (config.mode !== 'direct') {
      for (const [key,label] of [['primary','主代理'],['backup','备用代理']]) {
        if (config[key]) this.lines.push({label, dispatcher:new Socks5ProxyAgent(config[key]), failures:0})
      }
    }
    if (config.mode === 'direct' || config.mode === 'prefer') this.lines.push({label:'直连', failures:0})
  }
  current() { return this.lines.find(line => line.ok) }
  snapshot() {
    return {mode:this.mode, current:this.offline?'隔离演练':this.current()?.label || '暂停',
      lines:this.lines.map(({dispatcher, ...state}) => state)}
  }
  async check(line) {
    const start = Date.now()
    const prior = line.failures
    const version = line.version
    try {
      const response = await this.request(target,{method:'HEAD',dispatcher:line.dispatcher,
        redirect:'manual',signal:AbortSignal.timeout(8000)})
      if (version !== line.version) return
      Object.assign(line,{ok:true, failures:0, error:'', ms:Date.now()-start})
      if (prior >= 3) this.notify(line.label + ' 已恢复')
    } catch (error) {
      line.ok = false
      line.error = reason(error)
      line.ms = null
      if (++line.failures === 3) this.notify(line.label + ' 连续三次检测失败，' + line.error)
    } finally { line.time = Date.now() }
  }
  async inspectLines() {
    const fallback = this.mode === 'prefer' ? this.lines.at(-1) : undefined
    await Promise.all(this.lines.filter(l => l !== fallback).map(l => this.check(l)))
    if (!fallback || this.closed) return
    if (this.lines.some(l => l.dispatcher && l.ok)) {
      Object.assign(fallback,{ok:false,ms:null,error:'待命',time:null,failures:0})
    } else await this.check(fallback)
  }
  async probe() {
    if (this.offline || this.closed) return
    if (!this.pending) {
      const old = this.last
      this.pending = this.inspectLines().then(() => {
        this.last = this.current()?.label || '暂停'
        if (old !== this.last && (old || this.last !== this.lines[0]?.label)) this.notify('当前出口已变为' + this.last)
      }).finally(() => {this.pending = null})
    }
    return this.pending
  }
  async exitIP() {
    const line = this.current()
    if (!line || this.offline || this.closed) throw Error('出口不可用')
    const response = await this.request('https://api.ipify.org/',{dispatcher:line.dispatcher,
      redirect:'error',signal:AbortSignal.timeout(6000)})
    const ip = (await response.text()).trim()
    if (!response.ok || !isIPv4(ip)) throw Error('出口查询失败')
    return {label:line.label,ip}
  }
  async run(url, options) {
    if (this.offline || this.closed) throw Error('隔离或切换中，已阻止云请求')
    const u = new URL(url)
    if (u.protocol !== 'https:' || u.port || !u.hostname.endsWith('.ctapi.ctyun.cn')) throw Error('非天翼云接口')
    if (!this.current() && (!this.last || this.lines.some(l => !l.time || Date.now()-l.time>60000))) await this.probe()
    const line = this.current()
    if (!line || this.closed) throw Error('无可用出口，已暂停，请检查代理设置')
    try {
      return await this.request(u,{...options,dispatcher:line.dispatcher,redirect:'error'})
    } catch (error) {
      line.ok = false
      line.version = (line.version || 0)+1
      line.error = reason(error)
      line.time = Date.now()
      line.ms = null
      const next = this.current()?.label || '暂停'
      if (this.last !== next) this.notify(line.label + ' ' + line.error + '，后续请求出口为' + next)
      this.last = next
      if (next === '暂停' && this.mode === 'prefer') void this.probe()
      throw Error(line.label + ' ' + line.error + '，请先核对执行结果')
    }
  }
  close() {
    this.closed = true
    for (const line of this.lines) line.dispatcher?.close().catch(()=>{})
  }
}
