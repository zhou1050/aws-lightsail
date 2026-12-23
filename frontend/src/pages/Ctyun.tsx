import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Space, message } from 'antd'
import { useNavigate } from 'react-router-dom'

const embedded = import.meta.env.VITE_CTYUN_ORIGIN === '/wing'
const origin = embedded ? location.origin : import.meta.env.VITE_CTYUN_ORIGIN
const tabs = [['dashboard','概览与续费'], ['cloud','账号与批量开通'], ['servers','实例运维'], ['tasks','任务日志'], ['ip-blacklist','IP 黑名单'], ['proxy','代理与告警']]

const tabUrl = (tab:string) => origin + (embedded ? '/wing' : '') + (tab === 'proxy' ? '/proxy.html' : '/#/console/' + tab)

export default function CtyunPage() {
  const frame = useRef<HTMLIFrameElement>(null)
  const [tab, setTab] = useState(new URLSearchParams(location.search).get('tab') === 'tasks' ? 'tasks' : 'dashboard')
  const [waiting, setWaiting] = useState(false)
  const navigate = useNavigate()
  useEffect(() => {
    function alert(e: MessageEvent) {
      if (e.origin === origin && e.source === frame.current?.contentWindow &&
          e.data?.type === 'ctyun:warning' && typeof e.data.message === 'string')
        message.warning(e.data.message, 8)
    }
    window.addEventListener('message',alert)
    return () => window.removeEventListener('message',alert)
  }, [])
  useEffect(() => {
    if (!waiting) return
    function receive(e: MessageEvent) {
      if (e.source !== frame.current?.contentWindow || e.origin !== origin) return
      if (e.data?.type === 'ctyun:login') {
        setWaiting(false)
        message.warning('请登录天翼云开机程序并检查连接')
      } else if (e.data?.type === 'ctyun:inventory' && Array.isArray(e.data.records)) {
        setWaiting(false)
        if (e.data.skipped) message.warning('已跳过缺少公网地址或标识的实例 ' + e.data.skipped + ' 台')
        if (!e.data.records.length) return message.info('没有可导入的实例')
        navigate('/assets', { state: { ctyunRecords: e.data.records } })
      }
    }
    window.addEventListener('message', receive)
    const timer = window.setTimeout(() => {
      message.error('天翼云工作台未响应')
      setWaiting(false)
    }, 10000)
    frame.current?.contentWindow?.postMessage('nk:inventory', origin)
    return () => { window.removeEventListener('message', receive); clearTimeout(timer) }
  }, [navigate, waiting])

  if (!embedded && (!origin || !/^https:\/\/[a-z0-9.-]+(:\d+)?$/i.test(origin) || origin === location.origin))
    return <Alert message="请配置独立的天翼云 HTTPS 站点" />
  return <>
    <Space wrap size={6} style={{marginBottom:8}}>
      <strong>天翼云</strong>
      {tabs.map(([key,label]) => <Button size="small" key={key} type={tab === key ? "primary" : "default"} aria-pressed={tab === key}
        onClick={() => { setTab(key); if (frame.current) frame.current.src = tabUrl(key) }}>{label}</Button>)}
      <Button type="primary" size="small" disabled={tab === 'proxy'} loading={waiting} onClick={() => setWaiting(true)}>导入到资产</Button>
      {!embedded && <span>独立登录，退出前请先注销天翼云会话</span>}
    </Space>
    <iframe ref={frame} title="天翼云开机" src={tabUrl(tab)}
      referrerPolicy="no-referrer" style={{width:'100%',height:'calc(100vh - 125px)',border:0}} />
  </>
}
