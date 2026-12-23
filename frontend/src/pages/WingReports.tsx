import {useState,useEffect} from 'react'
import {Alert,Button,Space,Table,Tag,Typography} from 'antd'
import {Link} from 'react-router-dom'
import api, {getErrorMessage} from '../api/client'

type Task={id:string;title:string;status:string;startedAt:number;finishedAt:number;targets?:unknown[]}
type Account={id:string;remark:string;name:string;monthCost:number;balance:number|null;costs:Record<string,number>;lastSyncAt:number;status:string;statusMessage:string}
type Server={id:string;name:string;accountId:string;expireAt:number;autoRenew:boolean|null;chargeType:string}
const date=(time:number)=>time?new Date(time).toLocaleString():'—'
const money=(n?:number|null)=>n==null?'—':'¥'+Number(n).toFixed(2)
const state:Record<string,string>={running:'运行中',success:'成功',partial:'部分成功',failed:'失败',cancelled:'已取消'}

export function WingTasks(){
  const [rows,set]=useState<Task[]>([])
  const [error,warn]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    const read=()=>api.get('/wing/tasks',{signal:controller.signal}).then(r=>{set(r.data.tasks);warn('')}).catch(e=>warn(getErrorMessage(e)))
    void read()
    const id=setInterval(()=>{if(!document.hidden)void read()},15000)
    return ()=>{clearInterval(id);controller.abort()}
  },[])
  return <details open={rows.length>0}>
    <summary>天翼云近期任务（{rows.length}）　<Link to="/ctyun?tab=tasks">查看全部与执行日志</Link></summary>
    {error && <Alert type="warning" message={error}/>}
    <Table size="small" rowKey="id" dataSource={rows} pagination={{pageSize:5,hideOnSinglePage:true}} columns={[
      {title:'任务',dataIndex:'title'},
      {title:'状态',render:(_,r)=><Tag color={r.status==='success'?'green':r.status==='running'?'blue':'orange'}>{state[r.status]||r.status}</Tag>},
      {title:'目标',render:(_,r)=>r.targets?.length??'—'},
      {title:'开始',render:(_,r)=>date(r.startedAt)},
      {title:'结束',render:(_,r)=>date(r.finishedAt)}
    ]}/>
  </details>
}

export default function Costs(){
  const [accounts,setAccounts]=useState<Account[]>([])
  const [servers,setServers]=useState<Server[]>([])
  const [warning,warn]=useState('')
  const [busy,setBusy]=useState(false)
  async function refresh(){
    setBusy(true)
    try{
      const {data}=await api.get('/wing/cloud/state')
      setAccounts(data.accounts);setServers(data.servers);warn('')
    }catch(e){warn(getErrorMessage(e))}finally{setBusy(false)}
  }
  useEffect(()=>{void refresh()},[])
  const due=servers.filter(s=>s.expireAt>0).sort((a,b)=>a.expireAt-b.expireAt)
  const valid=accounts.filter(a=>a.lastSyncAt && !a.statusMessage && a.status==='ok')
  return <Space direction="vertical" style={{width:'100%'}}>
    <Space wrap><h2>天翼云费用管理</h2><Button loading={busy} onClick={refresh}>刷新已同步数据</Button>
      <Link to="/ctyun">同步云资源</Link><a href="https://console.ctyun.cn" target="_blank" rel="noopener noreferrer">前往天翼云续费</a><Link to="/assets">其他资产月费用</Link></Space>
    {warning&&<Alert type="warning" message={warning}/>}
    <Space wrap><strong>本月已同步消费 {money(valid.reduce((sum,a)=>sum+Number(a.monthCost),0))}</strong>
      <span>有效账号 {valid.length} / {accounts.length}</span>
      <Tag color="orange">7 天内到期 {due.filter(s=>s.expireAt>=Date.now() && s.expireAt-Date.now()<=604800000).length} 台</Tag>
      <Typography.Text type="secondary">以最近同步账单为准，余额接口未提供数据时显示 —</Typography.Text></Space>
    <Table size="small" rowKey="id" dataSource={accounts} pagination={false} scroll={{x:900}} columns={[
      {title:'业务账号',render:(_,a)=>a.remark||a.name},
      {title:'本月合计',render:(_,a)=>money(a.monthCost)},
      ...Object.entries({server:'主机',disk:'磁盘',eip:'公网 IP',other:'其他'}).map(([key,title])=>({title,render:(_:unknown,a:Account)=>money(a.costs?.[key])})),
      {title:'余额',render:(_,a)=>money(a.balance)},
      {title:'最近同步',render:(_,a)=><>{date(a.lastSyncAt)} {!valid.includes(a)&&<Tag color="orange">待核对</Tag>}</>}
    ]}/>
    <strong>实例到期与续费</strong>
    <Table size="small" rowKey="id" dataSource={due} pagination={{pageSize:25}} columns={[
      {title:'实例',dataIndex:'name'},
      {title:'账号',render:(_,s)=>{const a=accounts.find(r=>r.id===s.accountId);return a?.remark||a?.name}},
      {title:'到期时间',render:(_,s)=>date(s.expireAt)},
      {title:'剩余',render:(_,s)=>{const d=Math.ceil((s.expireAt-Date.now())/86400000);return <Tag color={d<=0?'red':d<=7?'orange':'green'}>{d<=0?'已到期':d+' 天'}</Tag>}},
      {title:'自动续费',render:(_,s)=>s.autoRenew==null?'未知':s.autoRenew?'已开启':'未开启'}
    ]}/>
  </Space>
}
