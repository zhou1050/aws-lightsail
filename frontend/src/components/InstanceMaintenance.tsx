import { Alert, Button, Form, Input, Modal, Radio, Space, message } from 'antd'
import { useState } from 'react'
import api, { getErrorMessage, type Instance } from '../api/client'

export default function InstanceMaintenance({ instance, onPasswordSaved }: {
  instance: Instance
  onPasswordSaved: () => void
}) {
  const [operation, setOperation] = useState<'ports' | 'password' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [form] = Form.useForm()
  const mode = Form.useWatch('login_mode', form)
  const windows = /windows|^win_/i.test(instance.blueprint_id || '')
  const params = { credential_id: instance.credential_id }
  const close = () => {
    setOperation(null)
    setError('')
    form.resetFields()
  }

  const submit = async () => {
    let values
    if (operation === 'password') {
      values = await form.validateFields().catch(() => null)
      if (!values) return
    }
    setBusy(true)
    setError('')
    try {
      const payload = operation === 'password' ? {
        new_password: values.password,
        current_password: values.login_mode === 'current' ? values.current_password : null,
        use_temporary_key: values.login_mode === 'aws',
      } : null
      const response = await api.post<{ message: string; password_verified?: boolean }>(
        `/instances/${encodeURIComponent(instance.region)}/${encodeURIComponent(instance.name)}/${operation === 'ports' ? 'open-ports' : 'password'}`,
        payload,
        { params, timeout: 180000 },
      )
      if (response.data.password_verified === false) message.warning(response.data.message, 10)
      else message.success(response.data.message)
      if (operation === 'password') onPasswordSaved()
      close()
    } catch (reason) {
      setError(getErrorMessage(reason))
    } finally {
      setBusy(false)
    }
  }

  return <>
    <Space wrap style={{ marginBottom: 12 }}>
      <Button disabled={instance.state !== 'running'} onClick={() => setOperation('ports')}>开放全部端口</Button>
      <Button disabled={instance.state !== 'running' || windows} onClick={() => setOperation('password')}>修改登录密码</Button>
    </Space>
    <Modal
      open={operation !== null}
      title={operation === 'ports' ? `开放全部端口 · ${instance.name}` : `修改 Linux 登录密码 · ${instance.name}`}
      okText="确认执行"
      cancelText="取消"
      confirmLoading={busy}
      closable={!busy}
      maskClosable={false}
      keyboard={!busy}
      cancelButtonProps={{ disabled: busy }}
      onCancel={close}
      onOk={() => void submit()}
      destroyOnClose
    >
      {operation === 'ports' ? <Alert showIcon type="warning"
        message="将向任意 IPv4/IPv6 地址开放所有协议的 0–65535 端口。"
        description="完成后从 AWS 读回规则验证，保留浏览器 SSH/RDP 入口。" /> : (
        <Form form={form} layout="vertical" preserve={false} disabled={busy}
          initialValues={{ login_mode: instance.root_password_saved ? 'saved' : 'aws' }}>
          <Form.Item name="login_mode" label="SSH 登录方式">
            <Radio.Group>
              <Space direction="vertical">
                <Radio value="saved" disabled={!instance.root_password_saved}>使用平台已保存的 root 密码</Radio>
                <Radio value="current">填写当前 root 密码</Radio>
                <Radio value="aws">使用 AWS 临时 SSH 密钥</Radio>
              </Space>
            </Radio.Group>
          </Form.Item>
          {mode === 'current' && <Form.Item name="current_password" label="当前 root 密码"
            rules={[{ required: true, message: '请输入当前密码' }]}>
            <Input.Password autoComplete="off" />
          </Form.Item>}
          <Alert showIcon type="info" style={{ marginBottom: 16 }} message="需要 22 端口可达。修改 root 和常见默认用户的密码，并启用 SSH 密码登录。"
            description={mode === 'aws' ? 'AWS 凭证需要 lightsail:GetInstanceAccessDetails 权限，实例需支持 AWS 临时密钥登录。' : undefined} />
          <Form.Item name="password" label="新密码" rules={[
            { required: true, message: '请输入新密码' },
            { min: 8, max: 64, message: '密码长度需为 8–64 位' },
            { validator: async (_, value) => {
              if (value && (value.trim() !== value || /[\x00-\x1f\x7f]/.test(value))) {
                throw new Error('密码不能包含首尾空格或控制字符')
              }
            } },
          ]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="confirm" label="确认新密码" dependencies={['password']} rules={[
            { required: true, message: '请再次输入新密码' },
            ({ getFieldValue }) => ({ validator: async (_, value) => {
              if (value !== getFieldValue('password')) throw new Error('两次密码不一致')
            } }),
          ]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      )}
      {error && <Alert showIcon type="error" style={{ marginTop: 12 }} message={error} />}
    </Modal>
  </>
}
