import type { Instance } from '../api/client'

export type JobState = 'queued' | 'connecting' | 'running' | 'success' | 'failed' | 'unknown' | 'cancelled'
export interface JobResult { state: JobState; detail: string }
export const interactiveEligible = (row: Instance) => row.credential_id != null && row.state === 'running' && !!row.public_ip && !!row.blueprint_id && !/windows|^win_|freebsd/i.test(row.blueprint_id)
export const interactiveKey = (row: Instance) => `${row.credential_id}/${row.region}/${row.name}`
export const appendOutput = (previous: string, chunk: string) => (previous + chunk).slice(-65536)

export function interactiveJob(row: Instance, options: { command: string; timeout_seconds: number; mode: string }, handlers: {
  socket: (socket: WebSocket) => void; ready: () => void; output: (data: string) => void
}): Promise<JobResult> {
  return new Promise((resolve) => {
    const path = `/api/instances/${encodeURIComponent(row.region)}/${encodeURIComponent(row.name)}/interactive-exec?credential_id=${row.credential_id}`
    const socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}${path}`)
    handlers.socket(socket)
    let ended = false
    const done = (result: JobResult) => {
      if (ended) return
      ended = true; window.clearTimeout(timer); resolve(result); socket.close()
    }
    const timer = window.setTimeout(() => done({ state: 'unknown', detail: '连接等待超时，执行状态未确认；请核对后再操作' }), (options.timeout_seconds + 60) * 1000)
    socket.onopen = () => socket.send(JSON.stringify({ type: 'auth', token: localStorage.getItem('token'), ...options, cols: 110, rows: 28 }))
    socket.onmessage = (event) => {
      if (ended) return
      try {
        const data = JSON.parse(event.data)
        if (data.type === 'ready') handlers.ready()
        if (data.type === 'output' && typeof data.data === 'string') handlers.output(data.data)
        if (data.type === 'error') done({ state: 'unknown', detail: data.message || '任务异常，执行状态未确认' })
        if (data.type === 'result') done({ state: data.interrupted ? 'cancelled' : !data.timed_out && data.exit_status === 0 ? 'success' : 'failed', detail: data.message || `退出码 ${data.exit_status}` })
      } catch { done({ state: 'unknown', detail: '无法读取任务消息，执行状态未确认' }) }
    }
    socket.onclose = () => done({ state: 'unknown', detail: '连接已断开，执行状态未确认；不会自动重新下发' })
    socket.onerror = () => done({ state: 'unknown', detail: '交互连接失败，请检查登录状态、网络或服务器；不会自动重试' })
  })
}
