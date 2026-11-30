import { Alert, Button, Checkbox, Form, Input, Modal, Select, Space, Typography } from 'antd'
import { useEffect, useState } from 'react'
import api, { Instance, getErrorMessage } from '../api/client'

interface Blueprint { blueprint_id: string; name: string; version?: string; type?: string; platform?: string; is_active: boolean }
interface Bundle { bundle_id: string; name: string; price?: number; cpu_count?: number; ram_size_in_gb?: number; supported_platforms: string[] }
interface Result { name: string; region: string; credential_id: number; complete: boolean; message: string }

export default function SystemReset({ instance, onClose, onDone }: {
  instance: Instance | null; onClose: () => void; onDone: () => void
}) {
  const [form] = Form.useForm()
  const [blueprints, setBlueprints] = useState<Blueprint[]>([])
  const [bundles, setBundles] = useState<Bundle[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Result | null>(null)
  const blueprintId = Form.useWatch('blueprint_id', form)
  const platform = blueprints.find((b) => b.blueprint_id === blueprintId)?.platform
  const compatibleBundles = bundles.filter((b) => platform && b.supported_platforms.includes(platform))
  const canKeepIp = !!instance?.is_static_ip && !instance?.xiaov2board_node_id

  useEffect(() => {
    if (!instance) return
    let active = true
    setBlueprints([])
    setBundles([])
    setResult(null)
    setError('')
    setConfirmed(false)
    setLoading(true)
    form.resetFields()
    form.setFieldsValue({
      new_instance_name: instance.name.slice(0, 42) + '-reset-' + Date.now().toString(36),
      keep_static_ip: false,
    })
    const params = { credential_id: instance.credential_id, region: instance.region }
    void Promise.all([
      api.get<Blueprint[]>('/catalog/blueprints', { params }),
      api.get<Bundle[]>('/catalog/bundles', { params }),
    ]).then(([bp, bundle]) => {
      if (!active) return
      setBlueprints(bp.data.filter((b) => b.type === 'os' && !b.blueprint_id.toLowerCase().startsWith('freebsd') && ['LINUX_UNIX', 'WINDOWS'].includes(b.platform || '')))
      setBundles(bundle.data)
    }).catch((reason) => { if (active) setError(getErrorMessage(reason)) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [instance])

  useEffect(() => {
    if (!saving) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [saving])

  const close = () => {
    if (saving) return
    form.resetFields()
    onClose()
  }
  const submit = async () => {
    if (!instance || !confirmed || saving || result) return
    let values
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    Modal.confirm({
      title: '确认重置系统',
      content: <Space direction="vertical">
        <Typography.Text>原实例：{instance.name}。新实例：{values.new_instance_name}。</Typography.Text>
        <Typography.Text>目标系统：{blueprints.find((b) => b.blueprint_id === values.blueprint_id)?.name}。</Typography.Text>
        <Typography.Text>{values.keep_static_ip
          ? '新机准备完成后会把原静态 IP 切换到新机，原服务会中断。'
          : '新机使用新的动态公网 IP，原 IP 不迁移。'}</Typography.Text>
        <Typography.Text>新实例额外计费并占用配额。旧数据不复制，旧实例保留并继续计费；请核对完成后自行处理。</Typography.Text>
      </Space>,
      okText: '确认创建新系统', cancelText: '返回检查', okButtonProps: { danger: true },
      onOk: async () => {
        setSaving(true)
        setError('')
        try {
          const { password_confirm: _, ...payload } = values
          const response = await api.post<Result>(
            `/instances/${instance.region}/${instance.name}/reset-system`,
            { ...payload, confirm_reset: true },
            { params: { credential_id: instance.credential_id }, timeout: 600000 },
          )
          setResult(response.data)
          form.setFieldsValue({ password: '', password_confirm: '' })
          setConfirmed(false)
          onDone()
        } catch (reason) {
          setConfirmed(false)
          setError(getErrorMessage(reason) + ' 请在实例列表按新名称核对结果，确认后再决定下一步。')
          throw reason
        } finally {
          setSaving(false)
        }
      },
    })
  }

  return <Modal open={!!instance} title={`重置系统 · ${instance?.name || ''}`} width={720}
    maskClosable={false} keyboard={!saving} closable={!saving} onCancel={close}
    footer={[
      <Button key="close" disabled={saving} onClick={close}>关闭</Button>,
      result ? <Button key="details" type="primary" onClick={() => {
        window.location.href = `/instances/${result.region}/${result.name}?credential_id=${result.credential_id}`
      }}>查看新实例</Button> : <Button key="submit" danger type="primary" loading={saving}
        disabled={!confirmed || loading} onClick={() => void submit()}>重置系统</Button>,
    ]}
  >
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert type="warning" showIcon message="通过新建干净系统实现重置"
        description="原实例及数据保留，原实例不会自动停止或删除，并继续计费。新机使用不同名称，旧数据、节点绑定、监控及开机脚本不会复制，也不执行全局脚本。请备份所需数据；新实例需要可用配额。" />
      {instance?.xiaov2board_node_id && <Alert type="info" showIcon message="原实例已绑定面板节点"
        description="重置不会迁移节点或修改面板地址。可使用新 IP 创建干净系统；需要保留原静态 IP 时，请先解除节点绑定。" />}
      {saving && <Alert type="info" showIcon message="正在创建和检查新系统，请保持页面打开，不要重复提交。" />}
      {error && <Alert type="error" showIcon message={error} />}
      {result && <Alert type={result.complete ? 'success' : 'warning'} showIcon message={result.message} />}
      {!result && <Form form={form} layout="vertical" disabled={saving || loading} onValuesChange={() => setConfirmed(false)}>
        <Form.Item name="new_instance_name" label="新实例名称" rules={[
          { required: true, min: 2, max: 64, pattern: /^[a-zA-Z0-9][a-zA-Z0-9-]*$/, message: '请输入 2–64 位字母、数字或连字符' },
          { validator: async (_, value) => { if (value === instance?.name) throw new Error('新名称需与原实例不同') } },
        ]}><Input /></Form.Item>
        <Form.Item name="blueprint_id" label="目标系统" rules={[{ required: true, message: '请选择目标系统' }]}>
          <Select loading={loading} showSearch optionFilterProp="label" placeholder="选择 Debian、Ubuntu、Windows 等可用系统"
            options={blueprints.map((b) => ({ value: b.blueprint_id, label: `${b.name} ${b.version || ''} · ${b.platform} (${b.blueprint_id})` }))}
            onChange={() => form.setFieldsValue({ bundle_id: undefined })} />
        </Form.Item>
        <Form.Item name="bundle_id" label="套餐" rules={[{ required: true, message: '请选择支持该系统的套餐' }]}>
          <Select placeholder="先选择目标系统" options={compatibleBundles.map((b) => ({
            value: b.bundle_id, label: `${b.name} · $${b.price ?? '?'}/月 · ${b.cpu_count} vCPU · ${b.ram_size_in_gb} GB`,
          }))} />
        </Form.Item>
        <Form.Item name="password" label="新登录密码"
          extra={platform === 'WINDOWS' ? '设置 Windows Administrator 密码，首次启动初始化后生效。建议同时包含大小写字母、数字和符号。' : '设置 Linux root 与常见默认用户密码，首次启动初始化后生效。'}
          rules={[
            { required: true, min: 8, max: 64, message: '密码需要 8–64 位' },
            { validator: async (_, value) => {
              if (value && (value !== value.trim() || /[\x00-\x1f\x7f]/.test(value))) throw new Error('不能包含首尾空格或控制字符')
              if (value && platform === 'WINDOWS') {
                const groups = [/[a-z]/.test(value), /[A-Z]/.test(value), /[0-9]/.test(value), /[^a-zA-Z0-9]/.test(value)]
                if (groups.filter(Boolean).length < 3 || /administrator/i.test(value)) throw new Error('Windows 密码至少包含三类字符，不能含 Administrator')
                if (/["'`]/.test(value)) throw new Error('Windows 密码不能含引号或反引号')
              }
            } },
          ]}><Input.Password autoComplete="new-password" /></Form.Item>
        <Form.Item name="password_confirm" label="确认新密码" dependencies={['password']} rules={[
          { required: true, message: '请再次输入新密码' },
          { validator: async (_, value) => { if (value !== form.getFieldValue('password')) throw new Error('两次密码不一致') } },
        ]}><Input.Password autoComplete="new-password" /></Form.Item>
        <Form.Item name="keep_static_ip" valuePropName="checked"
          extra={canKeepIp ? '新实例运行且防火墙开放后才迁移，并读回验证；迁移失败会尝试恢复原绑定。' : '原实例无静态 IP 或已绑定节点，当前使用新 IP。'}>
          <Checkbox disabled={!canKeepIp || saving || loading}>保留原静态 IP（{instance?.public_ip || '无'}）</Checkbox>
        </Form.Item>
        <Typography.Paragraph type="secondary">新实例自动开放全部防火墙端口；使用新 IP 时为动态公网 IP，可在实例详情中分配静态 IP。</Typography.Paragraph>
        <Checkbox checked={confirmed} disabled={saving || loading} onChange={(event) => setConfirmed(event.target.checked)}>
          我确认新建系统、不复制旧数据，并理解两台实例的计费及 IP 切换影响
        </Checkbox>
      </Form>}
    </Space>
  </Modal>
}
