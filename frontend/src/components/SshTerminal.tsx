import { Alert, Button, Modal, Select, Space, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import type { Instance } from '../api/client'

export default function SshTerminal({ instance, onClose }: { instance: Instance | null; onClose: () => void }) {
  const container = useRef<HTMLDivElement>(null)
  const socket = useRef<WebSocket | null>(null)
  const [mode, setMode] = useState<'saved' | 'aws'>('saved')
  const [attempt, setAttempt] = useState(0)
  const [status, setStatus] = useState('连接中')
  const [error, setError] = useState<string | null>(null)
  const [mounted, setMounted] = useState(false)
  useEffect(() => {
    if (instance) setMode(instance.root_password_saved === false ? 'aws' : 'saved')
  }, [instance])
  useEffect(() => {
    if (!instance || !mounted || !container.current) return
    setError(null); setStatus('连接中')
    const terminal = new Terminal({ cursorBlink: true, fontSize: 13, scrollback: 3000, theme: { background: '#101827' } })
    const fit = new FitAddon(); terminal.loadAddon(fit); terminal.open(container.current)
    const path = `/api/instances/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}/terminal?credential_id=${instance.credential_id}`
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}${path}`)
    socket.current = ws
    let ready = false, failed = false, disposed = false
    const size = () => { fit.fit(); return { cols: Math.min(500, Math.max(20, terminal.cols)), rows: Math.min(200, Math.max(5, terminal.rows)) } }
    ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token: localStorage.getItem('token'), mode, ...size() }))
    ws.onmessage = (event) => {
      if (disposed) return
      const message = JSON.parse(event.data)
      if (message.type === 'output') terminal.write(message.data)
      if (message.type === 'ready') { ready = true; setStatus(`已连接 · ${message.username}`); terminal.focus() }
      if (message.type === 'error') { failed = true; setError(message.message); setStatus('连接失败') }
      if (message.type === 'closed') { ready = false; setStatus(message.message) }
    }
    ws.onclose = () => { ready = false; if (!disposed && !failed) setStatus('连接已断开') }
    ws.onerror = () => { if (!disposed) { failed = true; setError('无法建立终端连接，请检查登录状态或网络后重试'); setStatus('连接失败') } }
    const input = terminal.onData((data) => { if (ready && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'input', data })) })
    const observer = new ResizeObserver(() => { if (disposed) return; const dims = size(); if (ready && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resize', ...dims })) })
    observer.observe(container.current)
    return () => { disposed = true; observer.disconnect(); input.dispose(); ws.close(); socket.current = null; terminal.dispose() }
  }, [instance, mounted, mode, attempt])
  return <Modal title={`SSH 登录 · ${instance?.name || ''}`} open={!!instance} width={1100}
    onCancel={onClose} footer={<Button onClick={onClose}>断开并关闭</Button>} destroyOnClose
    afterOpenChange={(open) => setMounted(open)} maskClosable={false}>
    <Space wrap style={{ marginBottom: 8 }}>
      <Select aria-label="SSH 登录方式" value={mode} style={{ width: 240 }} onChange={setMode} options={[
        { value: 'saved', label: '已保存的 root 密码' }, { value: 'aws', label: 'AWS 临时 SSH 密钥' },
      ]} />
      <Button onClick={() => setAttempt((value) => value + 1)}>重新连接</Button>
      <Typography.Text>{status}</Typography.Text>
    </Space>
    <Alert type="info" showIcon style={{ marginBottom: 8 }} message="无需再次输入密码。保存密码失效时可切换 AWS 临时密钥；临时密钥需 AWS 凭证有效且具有 GetInstanceAccessDetails 权限。"
      description="切换方式会重连。终端不记录输入输出；空闲 5 分钟或连接满 20 分钟会断开。关闭终端可能结束前台进程，长任务请使用 tmux / screen。" />
    {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
    <div ref={container} aria-label="SSH 交互终端" style={{ height: 'min(55vh, 520px)', minHeight: 220, padding: 6, background: '#101827', overflow: 'hidden' }} />
  </Modal>
}
