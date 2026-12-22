import { Alert, Button, Modal, Select, Space, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { TERMINAL_LOG_LINES, copyTerminalLog, terminalLogFilename, terminalLogSnapshot } from '../utils/terminalLogs'
import type { Instance } from '../api/client'

export default function SshTerminal({ instance, onClose, profileId }: { instance: Instance | null; profileId?: number; onClose: () => void }) {
  const container = useRef<HTMLDivElement>(null)
  const terminalRef = useRef<Terminal | null>(null)
  const pendingOutput = useRef<Promise<void>>(Promise.resolve())
  const [logReady, setLogReady] = useState(false)
  const [logBusy, setLogBusy] = useState(false)
  const [logMessage, setLogMessage] = useState('')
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
    const terminal = new Terminal({ cursorBlink: true, fontSize: 13, scrollback: TERMINAL_LOG_LINES, theme: { background: '#101827' } })
    terminalRef.current = terminal; pendingOutput.current = Promise.resolve(); setLogReady(true); setLogMessage('')
    const fit = new FitAddon(); terminal.loadAddon(fit); terminal.open(container.current)
    const path = profileId ? `/api/server-ops/${profileId}/terminal` : `/api/instances/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}/terminal?credential_id=${instance.credential_id}`
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}${path}`)
    socket.current = ws
    let ready = false, failed = false, disposed = false
    const outputCallbacks = new Set<() => void>()
    const size = () => { fit.fit(); return { cols: Math.min(500, Math.max(20, terminal.cols)), rows: Math.min(200, Math.max(5, terminal.rows)) } }
    ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token: localStorage.getItem('token'), mode, ...size() }))
    ws.onmessage = (event) => {
      if (disposed) return
      const message = JSON.parse(event.data)
      if (message.type === 'output') pendingOutput.current = new Promise<void>((resolve) => {
        const done = () => { outputCallbacks.delete(done); resolve() }
        outputCallbacks.add(done); terminal.write(message.data, done)
      })
      if (message.type === 'ready') { ready = true; setStatus(`已连接 · ${message.username}`); terminal.focus() }
      if (message.type === 'error') { failed = true; setError(message.message); setStatus('连接失败') }
      if (message.type === 'closed') { ready = false; setStatus(message.message) }
    }
    ws.onclose = () => { ready = false; if (!disposed && !failed) setStatus('连接已断开') }
    ws.onerror = () => { if (!disposed) { failed = true; setError('无法建立终端连接，请检查登录状态或网络后重试'); setStatus('连接失败') } }
    const input = terminal.onData((data) => { if (ready && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'input', data })) })
    const observer = new ResizeObserver(() => { if (disposed) return; const dims = size(); if (ready && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resize', ...dims })) })
    observer.observe(container.current)
    return () => { disposed = true; outputCallbacks.forEach((done) => done()); observer.disconnect(); input.dispose(); ws.close(); socket.current = null; terminalRef.current = null; setLogReady(false); terminal.dispose() }
  }, [instance, mounted, mode, attempt, profileId])
  const saveLog = async (kind: 'copy' | 'download') => {
    const terminal = terminalRef.current
    if (!terminal || logBusy) return
    setLogBusy(true); setLogMessage('')
    try {
      await pendingOutput.current
      if (terminalRef.current !== terminal) return
      const snapshot = terminalLogSnapshot(terminal.buffer.active)
      if (!snapshot.lines) { setLogMessage('暂无日志'); return }
      if (kind === 'copy') await copyTerminalLog(snapshot.text)
      else {
        const url = URL.createObjectURL(new Blob(['\uFEFF', snapshot.text], { type: 'text/plain;charset=utf-8' }))
        const link = document.createElement('a')
        link.href = url; link.download = terminalLogFilename(instance?.name || 'server')
        document.body.appendChild(link); link.click(); link.remove()
        window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      }
      if (terminalRef.current === terminal) setLogMessage(`已${kind === 'copy' ? '复制' : '导出'} ${snapshot.lines} 行`)
    } catch (reason) {
      if (terminalRef.current === terminal) setLogMessage(reason instanceof Error ? reason.message : '日志操作失败，请重试或导出')
    } finally { setLogBusy(false) }
  }
  return <Modal title={`SSH 登录 · ${instance?.name || ''}`} open={!!instance} width={1100}
    onCancel={onClose} footer={<Button onClick={onClose}>断开并关闭</Button>} destroyOnClose
    afterOpenChange={(open) => setMounted(open)} maskClosable={false}>
    <Space wrap style={{ marginBottom: 8 }}>
      {!profileId && <Select aria-label="SSH 登录方式" value={mode} style={{ width: 240 }} onChange={setMode} options={[
        { value: 'saved', label: '已保存的 root 密码' }, { value: 'aws', label: 'AWS 临时 SSH 密钥' },
      ]} />}
      <Button size="small" onClick={() => setAttempt((value) => value + 1)}>重新连接</Button>
      <Button size="small" disabled={!logReady || logBusy} onClick={() => void saveLog('copy')}>复制日志</Button>
      <Button size="small" disabled={!logReady || logBusy} onClick={() => void saveLog('download')}>导出日志</Button>
      {logMessage && <Typography.Text role="status" style={{ fontSize: 12 }}>{logMessage}</Typography.Text>}
      <Typography.Text>{status}</Typography.Text>
    </Space>
    <Alert type="info" showIcon style={{ marginBottom: 8 }} message="当前窗口最多复制／导出最近 10000 显示行。"
      description="关闭或重连会清空，清屏覆盖的内容无法恢复。空闲 5 分钟／连接满 20 分钟断开；长任务请用 tmux / screen。" />
    {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
    <div ref={container} aria-label="SSH 交互终端" style={{ height: 'min(50vh, 520px)', minHeight: 220, padding: 6, background: '#101827', overflow: 'hidden' }} />
  </Modal>
}
