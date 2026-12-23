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
