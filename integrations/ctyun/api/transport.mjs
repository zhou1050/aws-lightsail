import { Socks5ProxyAgent, fetch as request } from 'undici'

export function cloudFetch(proxy, offline = false) {
  let dispatcher
  if (proxy) {
    try {
      const u = new URL(proxy)
      if (u.protocol !== 'socks5:' || !u.hostname || !u.port || u.search || u.hash || u.pathname) throw Error()
      dispatcher = new Socks5ProxyAgent(u)
    } catch { throw Error('Invalid CTYUN_SOCKS5 configuration') }
  }
  return (url, options) => {
    const target = new URL(url)
    if (offline || target.protocol !== 'https:' || target.port ||
        !target.hostname.endsWith('.ctapi.ctyun.cn')) throw Error('Cloud request blocked')
    return request(target, { ...options, redirect: 'error', dispatcher })
  }
}
