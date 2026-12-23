// Only the configured parent may request the cached public inventory.
window.addEventListener('message', async event => {
  if (parent === window || event.source !== parent || event.origin !== window.nkParent ||
      event.data !== 'nk:inventory') return
  try {
    const response = await fetch('/api/cloud/state', { cache: 'no-store' })
    if (!response.ok) throw Error()
    const {servers} = await response.json()
    const records = servers.filter(s => s.provider === 'ctyun' && s.publicIp && s.accountId && s.instanceId && s.region)
      .map(s => ({account: String(s.accountId), instance_id: s.instanceId, name: s.name,
        region: s.region, ip: s.publicIp, status: s.status,
        flavor: s.cpu && s.memory ? s.cpu + 'C / ' + s.memory + ' GB' : undefined}))
    parent.postMessage({type:'ctyun:inventory', records, skipped:servers.length-records.length}, event.origin)
  } catch {
    parent.postMessage({type:'ctyun:login'}, event.origin)
  }
})

let lastNotice=0
async function checkAlerts() {
  if (!window.nkParent || parent === window || document.hidden || location.hash.startsWith('#/login')) return
  try {
    const res=await fetch('/api/nk/proxy',{cache:'no-store'})
    if (!res.ok) return
    const {events,offline}=await res.json()
    if (offline || !events.length) return
    const latest=events[0]
    if (latest.time>lastNotice && (lastNotice || Date.now()-latest.time<60000)) {
      parent.postMessage({type:'ctyun:warning',message:'天翼云 · '+latest.message},window.nkParent)
    }
    lastNotice=latest.time
  } catch {}
}
setInterval(checkAlerts,15000)
