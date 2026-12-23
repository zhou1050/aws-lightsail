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
