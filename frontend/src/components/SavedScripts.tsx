import { useEffect, useId, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Modal, Space, Typography } from 'antd'
import api, { getErrorMessage } from '../api/client'
export interface SavedScript { id: number; name: string; command: string; timeout_seconds: number; concurrency: number }
export default function SavedScripts({ onUse, disabled, current }: { onUse: (script: SavedScript) => void; disabled?: boolean; current?: () => Partial<SavedScript> }) {
  const formId = useId()
  const [items, setItems] = useState<SavedScript[]>([])
  const [manage, setManage] = useState(false)
  const [editing, setEditing] = useState<number | 'new' | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm<SavedScript>()
  const load = async () => { try { setItems((await api.get<SavedScript[]>('/saved-scripts')).data); setError('') } catch(e) { setError(getErrorMessage(e)) } }
  useEffect(() => { void load(); const refresh = () => { void load() }; window.addEventListener('saved-scripts-changed', refresh); return () => window.removeEventListener('saved-scripts-changed', refresh) }, [])
  const edit = (item?: SavedScript) => {
    setEditing(item?.id ?? 'new')
    form.resetFields()
    form.setFieldsValue(item || { name: '', command: '', timeout_seconds: 60, concurrency: 3, ...current?.() })
  }
  const save = async () => {
    const values = await form.validateFields().catch(() => null)
    if (!values) return
    setBusy(true)
    try {
      if (editing === 'new') await api.post('/saved-scripts', values)
      else await api.put('/saved-scripts/' + editing, values)
      setEditing(null); window.dispatchEvent(new Event('saved-scripts-changed')); await load()
    } catch(e) { setError(getErrorMessage(e)) } finally { setBusy(false) }
  }
  return <>
    <Space wrap size={[4, 4]} style={{ marginBlock: 4 }}>
      {items.map(item => <Button size="small" key={item.id} disabled={disabled} onClick={() => onUse(item)} title="载入脚本，核对后确认执行">{item.name}</Button>)}
      <Button size="small" type="link" onClick={() => { setManage(true); void load() }}>管理快捷脚本</Button>
      {current && <Button size="small" type="link" onClick={() => edit()}>保存当前脚本</Button>}
    </Space>
    {error && <Typography.Text type="danger" style={{ fontSize: 12 }}>{error}</Typography.Text>}
    <Modal title="快捷脚本" open={manage} onCancel={() => setManage(false)} footer={null} width={560}>
      <Button size="small" onClick={() => edit()}>新增脚本</Button>
      {items.map(item => <div key={item.id} style={{ display: 'flex', gap: 8, alignItems: 'center', paddingBlock: 4, borderBottom: '1px solid #f0f0f0' }}>
        <Typography.Text ellipsis style={{ flex: 1 }}>{item.name}</Typography.Text>
        <Button size="small" onClick={() => edit(item)}>编辑</Button>
        <Button size="small" danger onClick={() => Modal.confirm({ title: '删除快捷脚本“' + item.name + '”？', onOk: async () => { try { await api.delete('/saved-scripts/' + item.id); window.dispatchEvent(new Event('saved-scripts-changed')); await load() } catch(e) { setError(getErrorMessage(e)); throw e } } })}>删除</Button>
      </div>)}
    </Modal>
    <Modal title={editing === 'new' ? '保存快捷脚本' : '编辑快捷脚本'} open={editing !== null} onCancel={() => { if (!busy) setEditing(null) }} onOk={() => void save()} confirmLoading={busy} width={620} destroyOnClose>
      <Alert type="info" message="保存后生成快捷按钮；点击载入，再核对已选设备并确认执行。" style={{ marginBottom: 8 }} />
      <Form name={formId} form={form} layout="vertical" size="small">
        <Form.Item name="name" label="按钮名称" rules={[{ required: true, whitespace: true, max: 60 }]} style={{ marginBottom: 8 }}><Input /></Form.Item>
        <Form.Item name="command" label="脚本 / 命令" rules={[{ required: true, whitespace: true, max: 8000 }]} style={{ marginBottom: 8 }}><Input.TextArea rows={6} /></Form.Item>
        <Space wrap size={12}>
          <Form.Item name="timeout_seconds" label="超时（秒）" rules={[{ required: true, type: 'integer', min: 1, max: 300 }]} style={{ marginBottom: 8 }}><InputNumber min={1} max={300} /></Form.Item>
          <Form.Item name="concurrency" label="并发数" rules={[{ required: true, type: 'integer', min: 1, max: 10 }]} style={{ marginBottom: 8 }}><InputNumber min={1} max={10} /></Form.Item>
        </Space>
      </Form>
    </Modal>
  </>
}
