// Carry the current NodeKeeper bearer only on local Ctyun API requests.
(() => {
  const original = window.fetch.bind(window)
  window.fetch = (url, init={}) => {
    if (typeof url !== 'string' || !url.startsWith('/api/')) return original(url,init)
    if (url === '/api/auth/logout') {
      localStorage.removeItem('token')
      localStorage.removeItem('user')
      window.top.location.replace('/login')
      return Promise.resolve(Response.json({ok:true}))
    }
    const headers = new Headers(init.headers)
    headers.set('Authorization','Bearer '+(localStorage.getItem('token')||''))
    return original('/api/wing/'+url.slice(5),{...init,headers,redirect:'error',cache:'no-store'})
  }
  // The vendor uses named SSE events. Keep credentials out of query strings.
  window.EventSource = class extends EventTarget {
    static CLOSED = 2
    readyState = 0
    controller = new AbortController()
    constructor(url) {
      super()
      this.read(url).catch(()=>{
        if (!this.controller.signal.aborted) {
          this.readyState=2
          this.onerror?.()
        }
      })
    }
    close() { this.controller.abort(); this.readyState=2 }
    async read(url) {
      const res=await fetch(url,{signal:this.controller.signal})
      if (!res.ok) throw Error()
      this.readyState=1
      this.onopen?.()
      const reader=res.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer=''
      while(true) {
        const {done,value}=await reader.read()
        if(done) throw Error()
        buffer=(buffer+value).replaceAll('\r\n','\n')
        let end
        while((end=buffer.indexOf('\n\n'))>=0) {
          const record=buffer.slice(0,end)
          buffer=buffer.slice(end+2)
          const name=record.match(/^event: *(.*)$/m)?.[1]
          const data=record.match(/^data: *(.*)$/m)?.[1]
          if(name && data) this.dispatchEvent(new MessageEvent(name,{data}))
        }
      }
    }
  }
})()

// Add the credential fields only on the cloud-account page of the embedded console.
document.addEventListener('DOMContentLoaded', () => {
  let panel
  function update() {
    if (!location.hash.startsWith('#/console/cloud')) {
      panel?.remove()
      panel = undefined
      return
    }
    if (panel) return
    panel = document.createElement('section')
    panel.style.cssText = 'padding:8px 12px;display:flex;gap:8px;flex-wrap:wrap;align-items:center'
    const title = document.createElement('strong')
    title.textContent = '云账号密钥'
    const account = document.createElement('select')
    account.setAttribute('aria-label','选择账号查看密钥')
    account.add(new Option('选择账号查看密钥',''))
    const fields = ['Access Key ID','Access Key Secret'].map(label => {
      const input = document.createElement('input')
      input.type = 'text'
      input.readOnly = true
      input.autocomplete = 'off'
      input.spellcheck = false
      input.placeholder = label
      input.setAttribute('aria-label',label)
      input.style.width = 'min(300px, 100%)'
      return input
    })
    const status = document.createElement('span')
    status.setAttribute('role','status')
    const current = panel
    account.onchange = async () => {
      fields.forEach(input => { input.value = '' })
      status.textContent = ''
      const id = account.value
      if (!id) return
      try {
        const response = await fetch('/api/cloud/credentials/'+encodeURIComponent(id))
        if (!response.ok) throw Error()
        const credentials = await response.json()
        if (panel !== current || account.value !== id) return
        fields[0].value = credentials.accessKeyId || ''
        fields[1].value = credentials.accessKeySecret || ''
      } catch {
        if (panel === current && account.value === id) status.textContent = '读取密钥失败'
      }
    }
    panel.append(title,account,...fields,status)
    document.body.prepend(panel)
    fetch('/api/cloud/state').then(response => {
      if (!response.ok) throw Error()
      return response.json()
    }).then(({accounts}) => {
      for (const row of accounts) account.add(new Option(row.remark || row.name,row.id))
    }).catch(() => { status.textContent = '读取云账号失败' })
  }
  window.addEventListener('hashchange',update)
  update()
})
