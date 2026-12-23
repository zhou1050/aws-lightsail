import { useEffect, useState } from 'react'
import { Alert, Button, Checkbox, Form, Input, Modal, Select, Space, Table, Tabs, Tag, message } from 'antd'
import { Link, useSearchParams } from 'react-router-dom'
import api, { getErrorMessage } from '../api/client'

type Account = { id:string; name:string; remark:string; status:string; statusMessage?:string; monthCost?:number }
type Server = { id:string; name:string; accountId:string; regionName:string; publicIp:string; status:string; expireAt?:number; autoRenew?:boolean; key?:{mode:string}; ips?:{privateIp:string; publicIp:string}[] }
type Task = { id:string; title:string; status:string; startedAt?:number; targets?:{serverName?:string; status:string; logs?:string[]}[] }
type Region = { id:string; name:string; regionId:string; lastFlavor?:string }
type Spec = { regions:string[]; name:string; password:string; chargeType:string; period:number; image:string; bandwidth:number; lowBandwidth:number; autoRenew:boolean; keyMode:string }
type Quote = { price:number; unit:string; note:string }
type Values = Record<string,string>
type Dialog = { title:string; fields?:{key:string; label:string; options?:string[]}[]; initial?:Values; action:(v:Values)=>Promise<void> }
type Proxy = { mode:string; primary?:string; backup?:string }
const path = '/wing'
const date = (ms?:number) => ms ? new Date(ms).toLocaleString() : '—'
const name = (row:Account) => row.remark || row.name
const options = (values:string[]) => values.map(value=>({ value,label:value }))
const write = async (url:string, data?:unknown, method='post') => (await api.request({url:path+url, method,data,headers:{'X-App':'1'}})).data
const read = async <T,>(url:string) => (await api.get<T>(path+url)).data
const split = (value:string) => value.trim().split(/[\s,，]+/).filter(Boolean)
const failure = (error:unknown) => {
  const response = (error as {response?:{data?:{message?:string}}})?.response
  return response?.data?.message || getErrorMessage(error)
}
const initialSpec:Spec = { regions:[],name:'',password:'',chargeType:'prepaid',period:1,image:'ubuntu24',bandwidth:300,lowBandwidth:60,autoRenew:true,keyMode:'keep' }

export default function CtyunPage(){
  const [params,setParams]=useSearchParams()
  const tab=params.get('tab') || 'accounts'
  const [accounts,setAccounts]=useState<Account[]>([])
  const [servers,setServers]=useState<Server[]>([])
  const [tasks,setTasks]=useState<Task[]>([])
  const [selected,setSelected]=useState<string[]>([])
  const [account,setAccount]=useState('')
  const [regions,setRegions]=useState<Region[]>([])
  const [stock,setStock]=useState<Record<string,string>>({})
  const [quotas,setQuotas]=useState<unknown>()
  const [spec,setSpec]=useState(initialSpec)
  const [quote,setQuote]=useState<{result:Quote; spec:Spec; account:string; requestId:string}>()
  const [task,setTask]=useState<Task>()
  const [before,setBefore]=useState<number>()
  const [older,setOlder]=useState(false)
  const [blacklist,setBlacklist]=useState<{ip:string;note:string}[]>([])
  const [scope,setScope]=useState('*')
  const [proxy,setProxy]=useState<Proxy>({mode:'strict'})
  const [saved,setSaved]=useState<Record<string,Proxy>>({})
  const [proxyState,setProxyState]=useState<{offline:boolean;routes:Record<string,{current:string;lines:{label:string;ok?:boolean;error?:string;ms?:number}[]}>;events:{id:number;message:string;time:number}[]}>()
  const [dialog,setDialog]=useState<Dialog>()
  const [form]=Form.useForm<Values>()
  const [busy,setBusy]=useState(false)
  const [warning,setWarning]=useState('')
  const [query,setQuery]=useState('')
  async function refresh(){
    const state=await read<{accounts:Account[];servers:Server[]}>('/cloud/state')
    setAccounts(state.accounts);setServers(state.servers)
  }
  async function listTasks(cursor?:number){
    const result=await read<{tasks:Task[];hasMore:boolean}>('/tasks'+(cursor?'?before='+cursor:''))
    setTasks(result.tasks)
    setBefore(result.hasMore ? result.tasks[result.tasks.length - 1]?.startedAt : undefined)
  }
  async function loadProxy(){
    const config=await read<Record<string,Proxy>>('/nk/proxy-config')
    setSaved(config)
    setProxy(config[scope] || {mode:scope==='*'?'strict':'inherit'})
    setProxyState(await read('/nk/proxy'))
  }
  async function run(action:()=>Promise<void>){
    setBusy(true);setWarning('')
    try{await action()}catch(error){setWarning(failure(error))}
    finally{setBusy(false)}
  }
  useEffect(()=>{void run(refresh)},[])
  useEffect(()=>{
    if(tab==='tasks'){
      if(!older)void run(()=>listTasks())
      const timer=window.setInterval(()=>{if(!document.hidden&&!older)void listTasks().catch(()=>{})},15000)
      return ()=>clearInterval(timer)
    }
    if(tab==='blacklist')void run(async()=>setBlacklist((await read<{items:typeof blacklist}>('/ip-tools/blacklist')).items))
    if(tab==='proxy')void run(loadProxy)
  },[tab,older])
  useEffect(()=>{
    if(tab!=='proxy')return
    const timer=window.setInterval(()=>{if(!document.hidden)void read<NonNullable<typeof proxyState>>('/nk/proxy').then(setProxyState).catch(()=>{})},15000)
    return ()=>clearInterval(timer)
  },[tab])
  function ask(value:Dialog){
    form.resetFields();form.setFieldsValue(value.initial||{});setDialog(value)
  }
  function selectAccount(id:string){
    setAccount(id);setRegions([]);setQuotas(undefined);setStock({});setQuote(undefined)
    setSpec(previous=>({...previous,regions:[]}))
  }
  function change<K extends keyof Spec>(key:K,value:Spec[K]){
    setSpec(previous=>({...previous,[key]:value}));setQuote(undefined)
  }
  const orderPath='/cloud/accounts/'+account+'/ctyun-multi-ip'
  async function accountEditor(row?:Account){
    const credentials=row ? await read<Values>('/cloud/credentials/'+row.id) : {}
    ask({title:row?'编辑云账号':'添加云账号',
      fields:[{key:'remark',label:'备注'},{key:'accessKeyId',label:'Access Key ID'},{key:'accessKeySecret',label:'Access Key Secret'}],
      initial:{...credentials,remark:row?.remark||''},action:async values=>{
        const {remark,accessKeyId,accessKeySecret}=values
        await write('/cloud/accounts'+(row?'/'+row.id:''),{provider:'ctyun',remark:remark||'',credentials:{accessKeyId,accessKeySecret}},row?'patch':'post')
        await refresh()
      }})
  }
  function serverAction(action:string,row?:Server){
    const ids=row?[row.id]:selected.slice()
    if(!ids.length)return
    if(['start','stop','reboot'].includes(action)){
      ask({title:({start:'开机',stop:'关机',reboot:'重启'}[action]||action)+' · '+ids.length+' 台',action:async()=>{await write('/cloud/servers/action',{ids,action});await refresh()}})
      return
    }
    if(action==='release'||action==='replace'){
      ask({title:(action==='release'?'释放实例':'批量更换公网 IP')+' · '+ids.length+' 台',action:async()=>{
        await write(action==='release'?'/cloud/servers/release':'/ip-tools/replace',{serverIds:ids})
        setParams({tab:'tasks'})
      }})
      return
    }
    const base='/cloud/servers/'+row?.id
    const fields = action==='reinstall'?[{key:'password',label:'新 root 密码'}]:
      action==='key'?[{key:'password',label:'root 密码'},{key:'port',label:'端口'},{key:'mode',label:'密钥模式',options:['keep','once']}]:
      action==='ips'?[{key:'action',label:'操作',options:['add','replace','release']},{key:'privateIps',label:'网卡私网 IP'}]:
      action==='name'||action==='remark'?[{key:'text',label:action==='name'?'实例名称':'备注'}]:
      action==='key-mode'?[{key:'mode',label:'密钥模式',options:['keep','once']}]:undefined
    const titles:Record<string,string>={reinstall:'重装',key:'安装 SSH 密钥','key-mode':'设置密钥模式','key-trust':'信任 SSH 主机密钥','key-delete':'移除 SSH 密钥',ips:'管理公网 IP',name:'改名',remark:'修改备注'}
    ask({title:titles[action]+' · '+(row?.name||ids.length+' 台'),fields,
      initial:action==='key'?{port:'22',mode:'keep'}:action==='name'?{text:row?.name||''}:action==='ips'?{action:'replace',privateIps:(row?.ips||[]).map(ip=>ip.privateIp).join(', ')}:undefined,
      action:async values=>{
        if(action==='reinstall')await write('/cloud/servers/reinstall',{serverIds:ids,password:values.password})
        if(action==='key')await write(base+'/key',{password:values.password,port:Number(values.port),mode:values.mode})
        if(action==='key-mode')await write(base+'/key',{mode:values.mode},'put')
        if(action==='key-trust')await write(base+'/key/trust')
        if(action==='key-delete')await write(base+'/key',undefined,'delete')
        if(action==='ips')await write(base+'/ips',{action:values.action,privateIps:split(values.privateIps)})
        if(action==='name')await write(base,{name:values.text},'patch')
        if(action==='remark')await write(base+'/remark',{remark:values.text},'put')
        if(['reinstall','ips'].includes(action))setParams({tab:'tasks'})
        else await refresh()
      }})
  }
  const accountNames=new Map(accounts.map(row=>[row.id,name(row)]))
  const buttons=(actions:[string,string][],row?:Server)=>actions.map(([key,label])=><Button size="small" key={key} disabled={busy||(!row&&!selected.length)} onClick={()=>serverAction(key,row)}>{label}</Button>)
  const controls=<Space wrap>
    <Button size="small" type="primary" loading={busy} onClick={()=>void run(()=>accountEditor())}>添加账号</Button>
    <Button size="small" loading={busy} onClick={()=>void run(refresh)}>刷新</Button>
    <Button size="small" disabled={busy||!accounts.length} onClick={()=>void run(async()=>{
      const failed:string[]=[]
      for(const row of accounts){
        try{await write('/cloud/accounts/'+row.id+'/sync')}
        catch{failed.push(name(row))}
      }
      await refresh()
      if(failed.length)throw Error('同步失败 · '+failed.join('、'))
      message.success('账号同步完成')
    })}>同步全部</Button>
    <Link to="/costs">费用与到期</Link>
    <Link to="/assets">统一资产</Link>
  </Space>
  return <>
    {warning&&<Alert type="warning" showIcon closable onClose={()=>setWarning('')} message={warning}/>}
    <Tabs size="small" activeKey={tab} onChange={key=>setParams({tab:key})} items={[
      {key:'accounts',label:'云账号',children:<Space direction="vertical" style={{width:'100%'}}>
        {controls}
        <Table size="small" rowKey="id" pagination={false} dataSource={accounts} columns={[
          {title:'账号',render:(_,r)=>name(r)},{title:'状态',render:(_,r)=><Tag color={r.status==='ok'?'green':'orange'}>{({ok:'正常',syncing:'同步中',error:'异常'} as Record<string,string>)[r.status]||r.status}</Tag>},
          {title:'本月费用',render:(_,r)=>r.monthCost==null?'—':'¥'+r.monthCost},
          {title:'详情',dataIndex:'statusMessage'},
          {title:'操作',render:(_,r)=><Space wrap>
            <Button size="small" disabled={busy} onClick={()=>void run(()=>accountEditor(r))}>编辑与密钥</Button>
            <Button size="small" disabled={busy} onClick={()=>void run(async()=>{await write('/cloud/accounts/'+r.id+'/sync');await refresh()})}>同步</Button>
            <Button size="small" onClick={()=>{selectAccount(r.id);setParams({tab:'orders'})}}>批量开通</Button>
            <Button size="small" danger onClick={()=>ask({title:'移除云账号 '+name(r),action:async()=>{await write('/cloud/accounts/'+r.id,undefined,'delete');if(account===r.id)selectAccount('');await refresh()}})}>移除</Button>
          </Space>}
        ]}/>
      </Space>},
      {key:'orders',label:'报价与批量开通',children:<Space direction="vertical" style={{width:'100%'}}>
        <Space wrap>
          <Select disabled={busy} placeholder="选择业务账号" style={{width:200}} value={account||undefined} onChange={selectAccount} options={accounts.map(r=>({label:name(r),value:r.id}))}/>
          <Button size="small" disabled={!account||busy} onClick={()=>void run(async()=>setRegions(await read(orderPath+'/regions')))}>读取地域</Button>
          <Button size="small" disabled={!account||busy} onClick={()=>void run(async()=>{const rows=await read<{id:string;status:string;error:string}[]>(orderPath+'/stock?refresh=1');setStock(Object.fromEntries(rows.map(r=>[r.id,r.error||r.status])))})}>查询库存</Button>
          <Button size="small" disabled={!account||busy} onClick={()=>void run(async()=>setQuotas(await read(orderPath+'/quotas?refresh=1')))}>查询配额</Button>
        </Space>
        {quotas!==undefined&&<details open><summary>配额详情</summary><pre style={{maxHeight:180,overflow:'auto'}}>{JSON.stringify(quotas,null,2)}</pre></details>}
        <Form disabled={busy} layout="inline" size="small" style={{rowGap:8}}>
          <Form.Item label="地域"><Select mode="multiple" style={{minWidth:230}} value={spec.regions} onChange={(value:string[])=>change('regions',value)} options={regions.map(r=>({value:r.id,disabled:!r.regionId,label:[r.name,r.lastFlavor,stock[r.id]].filter(Boolean).join(' · ')}))}/></Form.Item>
          <Form.Item label="系统"><Select value={spec.image} options={options(['ubuntu24','debian12','centos8'])} onChange={v=>change('image',v)}/></Form.Item>
          <Form.Item label="计费"><Select value={spec.chargeType} options={[{label:'包月',value:'prepaid'},{label:'按量',value:'postpaid'}]} onChange={v=>change('chargeType',v)}/></Form.Item>
          {spec.chargeType==='prepaid'&&<><Form.Item label="月数"><Select value={spec.period} options={Array.from({length:12},(_,i)=>({value:i+1,label:i+1}))} onChange={v=>change('period',v)}/></Form.Item><Checkbox checked={spec.autoRenew} onChange={e=>change('autoRenew',e.target.checked)}>自动续费</Checkbox></>}
          <Form.Item label="高带宽 Mbps"><Input type="number" style={{width:85}} value={spec.bandwidth} onChange={e=>change('bandwidth',Number(e.target.value))}/></Form.Item>
          <Form.Item label="低带宽 Mbps"><Input type="number" style={{width:85}} value={spec.lowBandwidth} onChange={e=>change('lowBandwidth',Number(e.target.value))}/></Form.Item>
          <Form.Item label="实例名称"><Input aria-label="实例名称" value={spec.name} onChange={e=>change('name',e.target.value)}/></Form.Item>
          <Form.Item label="root 密码"><Input aria-label="root 密码" autoComplete="off" value={spec.password} onChange={e=>change('password',e.target.value)}/></Form.Item>
          <Form.Item label="密钥模式"><Select value={spec.keyMode} options={[{value:'keep',label:'保留'},{value:'once',label:'仅本次'}]} onChange={v=>change('keyMode',v)}/></Form.Item>
        </Form>
        <Space wrap>
          <Button loading={busy} disabled={!account||!spec.regions.length} onClick={()=>void run(async()=>{
            setQuote(undefined)
            const result=await write(orderPath+'/quote',{...spec,refresh:true}) as Quote
            const requestId=Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('')
            setQuote({result,spec:{...spec},account,requestId})
          })}>获取报价</Button>
          {quote&&<><strong>¥{quote.result.price} {quote.result.unit==='hour'?'/ 小时':'/ 订单'} · {quote.result.note}</strong>
          <Button type="primary" disabled={busy||spec.name.trim().length<2||spec.password.length<8} onClick={()=>{
            const submitted=quote
            ask({title:'确认付费开通 '+submitted.spec.regions.length+' 台，报价 ¥'+submitted.result.price,action:async()=>{
              const result=await write('/cloud/accounts/'+submitted.account+'/ctyun-multi-ip',{spec:submitted.spec,confirmedPrice:submitted.result.price,requestId:submitted.requestId,agreed:true})
              setQuote(undefined);setParams({tab:'tasks'});if(result?.id)setTask(result)
            }})
          }}>确认开通</Button></>}
        </Space>
      </Space>},
      {key:'servers',label:'实例运维',children:<Space direction="vertical" style={{width:'100%'}}>
        <Space wrap><Input.Search placeholder="实例、地域或 IP" onChange={e=>setQuery(e.target.value)} />
          {buttons([['start','开机'],['stop','关机'],['reboot','重启'],['reinstall','批量重装'],['replace','批量换 IP'],['release','批量释放']])}
          <Button size="small" onClick={()=>void run(refresh)}>刷新</Button><Link to="/costs">到期与续费</Link>
        </Space>
        <Table size="small" rowKey="id" pagination={{pageSize:25}} dataSource={servers.filter(r=>[r.name,r.publicIp,r.regionName].some(v=>v?.toLowerCase().includes(query.toLowerCase())))}
          rowSelection={{selectedRowKeys:selected,onChange:keys=>setSelected(keys.map(String))}} scroll={{x:850}} columns={[
            {title:'实例',dataIndex:'name'},{title:'账号',render:(_,r)=>accountNames.get(r.accountId)},
            {title:'地域',dataIndex:'regionName'},{title:'公网 IP',render:(_,r)=><details><summary>{r.publicIp||'—'}</summary>{r.ips?.map(ip=><div key={ip.privateIp}>{ip.privateIp} → {ip.publicIp||'—'}</div>)}</details>},
            {title:'状态',render:(_,r)=><Tag color={r.status==='running'?'green':'orange'}>{({running:'运行中',stopped:'已停止'} as Record<string,string>)[r.status]||r.status}</Tag>},
            {title:'到期',render:(_,r)=>date(r.expireAt)},
            {title:'操作',render:(_,r)=><details><summary>管理</summary><Space wrap>{buttons([['name','改名'],['remark','备注'],['key','安装密钥'],['key-mode','密钥模式'],['key-trust','信任主机'],['key-delete','移除密钥'],['ips','公网 IP']],r)}</Space></details>}
          ]}/>
      </Space>},
      {key:'tasks',label:'任务日志',children:<>
        <Space><Button size="small" onClick={()=>{setOlder(false);void run(()=>listTasks())}}>刷新</Button><Button size="small" disabled={!before} onClick={()=>{setOlder(true);void run(()=>listTasks(before))}}>更早任务</Button></Space>
        <Table size="small" rowKey="id" dataSource={tasks} pagination={{pageSize:12}} columns={[{title:'任务',dataIndex:'title'},{title:'状态',dataIndex:'status'},{title:'开始',render:(_,r)=>date(r.startedAt)},{title:'详情',render:(_,r)=><Button size="small" onClick={()=>void run(async()=>setTask(await read('/tasks/'+r.id)))}>日志</Button>}]}/>
      </>},
      {key:'blacklist',label:'IP 黑名单',children:<>
        <Button size="small" onClick={()=>ask({title:'添加黑名单',fields:[{key:'ips',label:'IP 地址'},{key:'note',label:'备注'}],action:async v=>{
          await write('/ip-tools/blacklist',{ips:split(v.ips),note:v.note||'',provider:'ctyun'})
          setBlacklist((await read<{items:typeof blacklist}>('/ip-tools/blacklist')).items)
        }})}>添加</Button>
        <Table size="small" rowKey="ip" dataSource={blacklist} columns={[{title:'IP',dataIndex:'ip'},{title:'备注',dataIndex:'note'},{title:'操作',render:(_,r)=><Button size="small" onClick={()=>ask({title:'移除 '+r.ip,action:async()=>{
          await write('/ip-tools/blacklist/remove',{ips:[r.ip]});setBlacklist((await read<{items:typeof blacklist}>('/ip-tools/blacklist')).items)
        }})}>移除</Button>}]}/>
      </>},
      {key:'proxy',label:'代理与告警',children:<Space direction="vertical" style={{width:'100%'}}>
        <Space wrap><Select style={{width:180}} value={scope} onChange={id=>{setScope(id);setProxy(saved[id]||{mode:'inherit'})}} options={[{value:'*',label:'默认策略'},...accounts.map(r=>({value:r.id,label:name(r)}))]}/>
          <Select style={{width:155}} value={proxy.mode} onChange={mode=>setProxy({...proxy,mode})} options={[
            ...(scope==='*'?[]:[{value:'inherit',label:'跟随默认'}]),{value:'strict',label:'强制代理'},{value:'prefer',label:'代理优先'},{value:'direct',label:'直接连接'}]}/>
          <Tag>{(proxyState?.routes[scope]||proxyState?.routes['*'])?.current||'待检测'}</Tag>
        </Space>
        {['strict','prefer'].includes(proxy.mode)&&<Space wrap>{(['primary','backup'] as const).map(key=><Input key={key} aria-label={key==='primary'?'主代理':'备用代理'} style={{width:345}} placeholder={key==='primary'?'主代理 socks5://':'备用代理 socks5://'} value={proxy[key]||''} onChange={e=>setProxy({...proxy,[key]:e.target.value})}/>)}</Space>}
        <Space wrap>
          <Button size="small" type="primary" disabled={busy} onClick={()=>ask({title:proxy.mode==='direct'||proxy.mode==='prefer'||(proxy.mode==='inherit'&&saved['*']?.mode!=='strict')?'确认允许直连并保存':'保存代理策略',action:async()=>{
            await write('/nk/proxy',{scope,...proxy,action:'save',allowDirect:true});await loadProxy()
          }})}>保存</Button>
          <Button size="small" disabled={busy||proxyState?.offline} onClick={()=>void run(async()=>{await write('/nk/proxy',{scope,action:'check'});setProxyState(await read('/nk/proxy'))})}>检测</Button>
          <Button size="small" disabled={busy||proxyState?.offline} onClick={()=>void run(async()=>{const result=await write('/nk/proxy',{scope,action:'ip'});message.info(result.label+' · '+result.ip)})}>查询出口 IP</Button>
        </Space>
        <Space wrap>{(proxyState?.routes[scope]||proxyState?.routes['*'])?.lines.map(line=><Tag key={line.label} color={line.ok?'green':line.error?'orange':'default'}>{line.label} · {line.ok?'正常 '+line.ms+' ms':line.error||'待检测'}</Tag>)}</Space>
        {proxyState?.events.map(e=><div key={e.id}>{date(e.time)} · {e.message}</div>)}
      </Space>}
    ]}/>
    <Modal forceRender open={!!dialog} title={dialog?.title} confirmLoading={busy} onCancel={()=>{if(!busy)setDialog(undefined)}} onOk={()=>void run(async()=>{
      const values=dialog?.fields ? await form.validateFields():{}
      await dialog?.action(values)
      setDialog(undefined);form.resetFields();message.success('操作已处理')
    })}>
      {warning&&<Alert type="warning" message={warning}/>}
      <Form form={form} layout="vertical" size="small">{dialog?.fields?.map(field=><Form.Item key={field.key} label={field.label} name={field.key} rules={['remark','note','text'].includes(field.key)?[]:[{required:true}]}>
        {field.options?<Select options={options(field.options)}/>:<Input autoComplete="off"/>}
      </Form.Item>)}</Form>
    </Modal>
    <Modal open={!!task} title={task?.title} footer={null} onCancel={()=>setTask(undefined)} width={760}>
      <Space><Tag>{task?.status}</Tag>{task&&<Button size="small" onClick={()=>void run(async()=>setTask(await read('/tasks/'+task.id)))}>刷新日志</Button>}</Space>
      {task?.targets?.map((target,i)=><details key={i} open={i===0}><summary>{target.serverName||'目标 '+(i+1)} · {target.status}</summary><pre style={{maxHeight:350,overflow:'auto'}}>{target.logs?.join('\n')}</pre></details>)}
    </Modal>
  </>
}
