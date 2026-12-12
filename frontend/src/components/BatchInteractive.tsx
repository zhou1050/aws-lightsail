import { Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import type { Instance } from '../api/client'
import { runBatch } from '../utils/batchCreate'
import { appendOutput, interactiveEligible, interactiveJob, interactiveKey, type JobState } from '../utils/interactiveBatch'

type Values = { command: string; mode: 'saved' | 'aws'; timeout_seconds: number; concurrency: number }
type Job = { key: string; instance: Instance; state: JobState; detail: string; output: string }
const labels: Record<JobState, string> = { queued: '排队中', connecting: '连接中', running: '执行中 / 可输入', success: '已完成', failed: '执行失败', unknown: '状态未确认', cancelled: '已请求中断' }

function Console({ output, onInput }: { output: string; onInput: (data: string) => void }) {
  const element = useRef<HTMLDivElement>(null), terminal = useRef<Terminal | null>(null)
  const callback = useRef(onInput), previous = useRef('')
  callback.current = onInput
  useEffect(() => {
    if (!element.current) return
    const term = new Terminal({ fontSize: 13, scrollback: 2000, cursorBlink: true, theme: { background: '#101827' } })
    const fit = new FitAddon(); term.loadAddon(fit); term.open(element.current); terminal.current = term
    const input = term.onData((data) => callback.current(data))
    const observer = new ResizeObserver(() => { fit.fit() }); observer.observe(element.current); fit.fit()
    return () => { observer.disconnect(); input.dispose(); term.dispose(); terminal.current = null }
  }, [])
  useEffect(() => {
    if (!terminal.current) return
    if (output.startsWith(previous.current)) terminal.current.write(output.slice(previous.current.length))
    else { terminal.current.reset(); terminal.current.write(output) }
    previous.current = output
  }, [output])
  return <div ref={element} aria-label="设备实时输出" style={{ height: 'min(38vh, 340px)', minHeight: 220, background: '#101827', padding: 4, overflow: 'hidden' }} />
}

export default function BatchInteractive({ selected, disabled, launch }: { selected: Instance[]; disabled: boolean; launch?: { command: string; timeout_seconds: number; concurrency: number } | null }) {
  const [open, setOpen] = useState(false), [running, setRunning] = useState(false)
  const [jobs, setJobs] = useState<Job[]>([]), [active, setActive] = useState(''), [answer, setAnswer] = useState('')
  const [receivers, setReceivers] = useState<React.Key[]>([])
  const [form] = Form.useForm<Values>()
  const sockets = useRef(new Map<string, WebSocket>()), states = useRef(new Map<string, JobState>())
  const cancelQueued = useRef(false), executing = useRef(false), mounted = useRef(true)
  const activeJob = jobs.find((job) => job.key === active)
  useEffect(() => {
    if (!launch || executing.current) return
    setOpen(true)
    form.setFieldsValue({ ...launch, timeout_seconds: Math.max(600, launch.timeout_seconds), mode: selected.some((row) => row.root_password_saved) ? 'saved' : 'aws' })
  }, [launch])
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; cancelQueued.current = true; sockets.current.forEach((socket) => socket.close()) } }, [])
  useEffect(() => {
    if (!running) return
    const leave = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', leave)
    return () => window.removeEventListener('beforeunload', leave)
  }, [running])
  const update = (key: string, patch: Partial<Job>) => {
    if (patch.state) states.current.set(key, patch.state)
    if (mounted.current) setJobs((old) => old.map((job) => job.key === key ? { ...job, ...patch } : job))
  }
  const input = (keys: string[], data: string) => {
    let sent = 0
    for (const key of keys) {
      const socket = sockets.current.get(key)
      if (states.current.get(key) === 'running' && socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'input', data })); sent++
      }
    }
    return sent
  }
  const interrupt = (keys: string[]) => keys.forEach((key) => {
    const socket = sockets.current.get(key)
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'cancel' }))
  })
  const start = async () => {
    if (executing.current) return
    const values = await form.validateFields().catch(() => null)
    if (!values || executing.current) return
    const targets = selected.filter((row) => interactiveEligible(row) && (values.mode === 'aws' || row.root_password_saved))
    if (!targets.length) { message.warning('没有符合登录方式的运行中 Linux 设备'); return }
    executing.current = true; cancelQueued.current = false; states.current.clear(); sockets.current.clear()
    const initial: Job[] = targets.map((instance) => ({ key: interactiveKey(instance), instance, state: 'queued', detail: '', output: '' }))
    initial.forEach((job) => states.current.set(job.key, job.state))
    setJobs(initial); setActive(initial[0].key); setReceivers([]); setAnswer(''); setRunning(true)
    try {
      await runBatch(initial, async (job) => {
        if (cancelQueued.current || !mounted.current) return { state: 'cancelled' as const, detail: '排队任务已取消，未下发' }
        update(job.key, { state: 'connecting' })
        try {
          return await interactiveJob(job.instance, values, {
            socket: (socket) => sockets.current.set(job.key, socket),
            ready: () => update(job.key, { state: 'running' }),
            output: (chunk) => { if (mounted.current) setJobs((old) => old.map((row) => row.key === job.key ? { ...row, output: appendOutput(row.output, chunk) } : row)) },
          })
        } finally { sockets.current.delete(job.key) }
      }, (index, result) => update(initial[index].key, result.status === 'fulfilled' ? result.value : { state: 'unknown', detail: '连接异常，执行状态未确认；请先核对，不要直接重复下发' }), values.concurrency)
    } finally { executing.current = false; if (mounted.current) setRunning(false) }
  }
  const close = () => {
    if (running) { message.info('请先中断全部任务，等待连接结束后再关闭'); return }
    setOpen(false); setJobs([]); setActive(''); setAnswer(''); setReceivers([]); states.current.clear(); form.resetFields()
  }
  const liveReceivers = receivers.map(String).filter((key) => states.current.get(key) === 'running')
  return <>
    <Button disabled={disabled || !selected.some(interactiveEligible)} onClick={() => { form.resetFields(); setOpen(true) }}>批量交互执行</Button>
    <Modal forceRender open={open} title="批量交互执行脚本 / 命令" width={1150} style={{ top: 20 }} styles={{ body: { maxHeight: 'calc(100dvh - 180px)', overflowY: 'auto' } }} maskClosable={false} keyboard={!running} closable={!running} onCancel={close}
      footer={<Space wrap>
        {running && <Button danger onClick={() => Modal.confirm({ title: '请求中断全部任务？', content: '排队任务不再下发；已启动的任务会收到中断请求。脚本自行启动的后台服务可能继续运行。', onOk: () => { cancelQueued.current = true; interrupt([...sockets.current.keys()]) } })}>中断全部任务</Button>}
        {!jobs.length && <Button type="primary" onClick={() => void start()}>确认开始交互执行</Button>}
        <Button disabled={running} onClick={close}>关闭</Button>
      </Space>}>
      <Alert type="info" showIcon message="实时查看每台提示，再决定发送给哪台设备"
        description="支持 Bash 语法和伪终端；仅处理运行中、有公网 IP 的 Linux 设备。不同设备可能提问不同，请确认同一提示后再广播。AWS 临时密钥登录会尝试免密码 sudo。等待输入也计入超时。关闭页面可能中断前台进程；断线不会自动重跑。" style={{ marginBottom: 12 }} />
      {!jobs.length ? <Form form={form} layout="vertical" initialValues={{ mode: selected.some((row) => row.root_password_saved) ? 'saved' : 'aws', timeout_seconds: 600, concurrency: 3 }}>
        <Typography.Text>当前选择 {selected.length} 台；不满足运行状态或登录条件的设备会跳过。</Typography.Text>
        <Form.Item name="mode" label="登录方式" rules={[{ required: true }]}><Select aria-label="交互登录方式" options={[{ value: 'saved', label: '已保存的 root 密码' }, { value: 'aws', label: 'AWS 临时 SSH 密钥' }]} /></Form.Item>
        <Form.Item name="command" label="脚本 / 命令（Bash，多行）" rules={[{ required: true, whitespace: true, max: 8000, message: '请输入最多 8000 字符的命令' }]}><Input.TextArea aria-label="交互脚本命令" rows={7} placeholder="粘贴原始安装命令。提问会实时显示，可单台输入或选择设备后广播答案。" /></Form.Item>
        <Space wrap>
          <Form.Item name="timeout_seconds" label="每台总超时（秒，含等待输入）" rules={[{ required: true, type: 'integer', min: 10, max: 1200 }]}><InputNumber aria-label="每台总超时" min={10} max={1200} /></Form.Item>
          <Form.Item name="concurrency" label="同时执行台数" rules={[{ required: true, type: 'integer', min: 1, max: 10 }]}><InputNumber aria-label="同时执行台数" min={1} max={10} /></Form.Item>
        </Space>
      </Form> : <Space direction="vertical" style={{ width: '100%' }}>
        <Typography.Text>已结束 {jobs.filter((row) => !['queued', 'connecting', 'running'].includes(row.state)).length} / {jobs.length} 台。点击设备名称查看该台实时输出。</Typography.Text>
        <Table<Job> size="small" rowKey="key" dataSource={jobs} pagination={false} scroll={{ x: 650, y: 210 }}
          rowSelection={{ selectedRowKeys: receivers, onChange: setReceivers, getCheckboxProps: (row) => ({ disabled: row.state !== 'running', 'aria-label': `广播到 ${row.instance.name}` }) }}
          columns={[
            { title: '设备', render: (_, row) => <Button type="link" size="small" onClick={() => setActive(row.key)}>{row.instance.name} · {row.instance.region} · #{row.instance.credential_id}</Button> },
            { title: '状态', width: 155, render: (_, row) => <Tag color={row.state === 'success' ? 'success' : row.state === 'running' ? 'processing' : ['failed', 'unknown'].includes(row.state) ? 'error' : undefined}>{labels[row.state]}</Tag> },
            { title: '详情', dataIndex: 'detail' },
          ]} />
        {activeJob && <>
          <Space wrap><Typography.Text strong>当前设备：{activeJob.instance.name} · {activeJob.instance.region} · #{activeJob.instance.credential_id}</Typography.Text>
            <Button size="small" danger disabled={!['running', 'connecting'].includes(activeJob.state)} onClick={() => interrupt([active])}>中断当前任务</Button>
          </Space>
          <Console key={active} output={activeJob.output} onInput={(data) => input([active], data)} />
          <Typography.Text type="secondary">终端键盘只发送给当前设备。每台保留最近 64K 字符，仅留在当前页面，不保存命令或输入输出。</Typography.Text>
        </>}
        <Input.Password aria-label="交互答案" value={answer} maxLength={16000} onChange={(event) => setAnswer(event.target.value)} placeholder="填写答案；留空表示仅发送回车" autoComplete="off" />
        <Space wrap>
          <Button disabled={activeJob?.state !== 'running'} onClick={() => { if (input([active], answer + '\n')) setAnswer('') }}>发送到当前设备并回车</Button>
          <Button disabled={!liveReceivers.length} onClick={() => {
            const selectedKeys = [...liveReceivers], data = answer + '\n'
            Modal.confirm({ title: `向选中的 ${selectedKeys.length} 台设备发送同一答案？`, content: `请确认这些设备正在等待同一个问题：${jobs.filter((row) => selectedKeys.includes(row.key)).map((row) => row.instance.name).join('、')}。未勾选的设备不会收到输入。`, onOk: () => { const count = input(selectedKeys, data); setAnswer(''); message.success(`已发送到 ${count} 台设备`) } })
          }}>向选中的 {liveReceivers.length} 台广播并回车</Button>
        </Space>
      </Space>}
    </Modal>
  </>
}
