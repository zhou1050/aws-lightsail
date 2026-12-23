const $ = id => document.getElementById(id)
const modes = {strict:'强制代理',prefer:'代理优先',direct:'直接连接'}
const time = t => t ? new Date(t).toLocaleString() : '—'
let data
let configs = {}
async function api(body) {
  const response = await fetch('/api/nk/proxy',{method:body?'POST':'GET',cache:'no-store',
    headers:body?{'X-App':'1','Content-Type':'application/json'}:{},body:JSON.stringify(body)})
  if (response.status===401) throw Error('请先在概览登录天翼云开机程序')
  const value=await response.json()
  if (!response.ok) throw Error(value.message||'连接失败')
  return value
}
function fields() {
  $('fields').hidden = !['strict','prefer'].includes($('mode').value)
}
function render(reset) {
  const key = $('scope').value
  const own = data.routes[key]
  const state = own || data.routes['*']
  if (reset) {
    $('mode').options[0].disabled = key==='*'
    $('mode').value = own?.mode || 'inherit'
    $('primary').value = configs[key]?.primary || ''
    $('backup').value = configs[key]?.backup || ''
    fields()
  }
  $('settings').hidden=false
  $('status').textContent=state.current
  $('status').className=data.offline?'':state.current==='暂停'?'bad':'ok'
  $('active').textContent=(own?'已保存':'继承默认')+' · '+modes[state.mode]
  $('check').disabled=$('ip').disabled=data.offline
  $('info').textContent=data.offline?'隔离环境禁止公网探测和通知，保存仅影响测试库。':data.webhook?'已配置 Webhook':'仅面板告警，未配置 Webhook'
  $('lines').replaceChildren()
  for (const line of state.lines) {
    const row=$('lines').insertRow()
    for (const v of [line.label,line.ok?'正常':line.error||'未检测',line.ms==null?'—':line.ms+' ms',line.failures,time(line.time)]) row.insertCell().textContent=v
    row.cells[1].className=line.ok?'ok':line.error?'bad':''
  }
  $('events').replaceChildren()
  if (!data.events.length) $('events').textContent='暂无告警'
  for (const e of data.events) {
    const el=document.createElement('div')
    el.textContent=[time(e.time),data.accounts.find(a=>a.id===e.scope)?.name||'默认',e.message,e.delivery].filter(Boolean).join(' · ')
    $('events').append(el)
  }
}
let busy=false
async function update(action) {
  if (busy) return
  const scope=$('scope').value,mode=$('mode').value
  const allowDirect=mode==='inherit'?data?.routes['*'].mode!=='strict':mode!=='strict'
  if(action==='save' && !confirm(allowDirect?'此策略允许暴露服务器直连出口，确认保存？':'将覆盖所选范围的策略，确认保存？'))return
  if(action==='ip' && !confirm('使用已保存出口向 api.ipify.org 查询公网 IP，不发送云凭证。继续？'))return
  busy=true
  $('scope').disabled=$('save').disabled=true
  try {
    if (action) {
      const result=await api({scope,action,...(action==='save'?{mode,allowDirect,primary:$('primary').value.trim(),backup:$('backup').value.trim()}:{})})
      $('result').textContent=action==='ip'?result.label+' · '+result.ip:action==='save'?'策略已保存':'检测完成'
    }
    const first=!data
    data=await api()
    if(first)for(const a of data.accounts)$('scope').add(new Option(a.remark||a.name,a.id))
    if (location.pathname.startsWith('/wing/') && (first || action==='save')) {
      const response = await fetch('/api/nk/proxy-config',{cache:'no-store'})
      if (response.ok) configs = await response.json()
      else $('result').textContent = '无法读取已保存的代理配置'
    }
    render(first||action==='save')
  }catch(e){$('result').textContent=e.message}
  finally{busy=false;$('scope').disabled=$('save').disabled=false}
}
$('scope').onchange=()=>{$('result').textContent='';render(true)}
$('mode').onchange=fields
for(const id of ['save','check','ip'])$(id).onclick=()=>update(id)
update()
setInterval(()=>{if(!document.hidden)update()},15000)
