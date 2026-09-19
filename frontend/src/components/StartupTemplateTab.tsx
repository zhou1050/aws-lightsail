import { Alert, Button, Card, Collapse, Form, Input, Select, Space, Table, Tag, Typography, message } from 'antd'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import api, { StartupTemplate, getErrorMessage } from '../api/client'
import VariablesEditor, { rowsToVariables, variablesToRows } from './VariablesEditor'

export default function StartupTemplateTab() {
  const [form] = Form.useForm()
  const [data, setData] = useState<StartupTemplate | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  const apply = (value: StartupTemplate) => {
    setData(value)
    form.setFieldsValue({
      script: value.script || '',
      mode: value.mode || 'once',
      variable_rows: variablesToRows(value.variables),
    })
  }

  useEffect(() => {
    void (async () => {
      try {
        const res = await api.get<StartupTemplate>('/startup-script/default')
        apply(res.data)
      } catch (err) {
        message.error(getErrorMessage(err))
      } finally {
        setLoading(false)
      }
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const save = async (values: Record<string, unknown>) => {
    setSaving(true)
    try {
      const res = await api.put<StartupTemplate>('/startup-script/default', {
        script: String(values.script || ''),
        mode: String(values.mode || 'once'),
        variables: rowsToVariables(values.variable_rows as never),
      })
      apply(res.data)
      message.success('默认开机脚本模板已保存，只影响以后创建和换机的机器')
    } catch (err) {
      message.error(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="实例没有自己的开机脚本时，创建和换机都会用这份模板"
        description={
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            <li>模板和变量都保存在数据库里，随时可改，不是写死的。开机指令可以是一行命令，也可以是完整脚本。</li>
            <li>
              升级 r7 之类的脚本：把新版本放到可下载的地址，再改下面的变量（如 R7_URL、R7_SHA256）即可，不用改模板。
            </li>
            <li>改动只影响以后创建/换机的机器；已在运行的机器不会自动更新，实例详情页会提示「尚未应用」。</li>
            <li>
              写法：<Typography.Text code>{'{{名称}}'}</Typography.Text> 引用变量，
              <Typography.Text code>{'{{名称|默认值}}'}</Typography.Text> 没定义时用默认值。
              值会自动做 shell 转义，所以写成 <Typography.Text code>{'KEY={{名称}}'}</Typography.Text> 即可，不要再加引号。
            </li>
            <li>单台实例想不一样：在该实例的详情页设置同名变量覆盖，不用复制整份脚本，模板升级仍会流到它。</li>
          </ul>
        }
      />
      <Card title="内置变量（自动填入）" size="small">
        <Table
          size="small"
          pagination={false}
          rowKey="name"
          dataSource={Object.entries(data?.builtin_variables || {}).map(([name, description]) => ({ name, description }))}
          columns={[
            { title: '变量', dataIndex: 'name', width: 180, render: (v: string) => <Typography.Text code>{`{{${v}}}`}</Typography.Text> },
            { title: '含义', dataIndex: 'description' },
          ]}
        />
      </Card>
      <Card
        title="默认开机脚本模板"
        loading={loading}
        extra={
          data?.updated_at ? (
            <Tag>上次保存 {dayjs(data.updated_at).format('YYYY-MM-DD HH:mm')}</Tag>
          ) : (
            <Tag color="orange">尚未设置</Tag>
          )
        }
      >
        <Form form={form} layout="vertical" onFinish={(v) => void save(v)}>
          <Collapse
            size="small"
            style={{ marginBottom: 16 }}
            items={(data?.examples || []).map((example, index) => ({
              key: String(index),
              label: example.name,
              children: (
                <>
                  <Typography.Paragraph type="secondary">{example.note}</Typography.Paragraph>
                  <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, maxHeight: 220, overflow: 'auto' }}>{example.text}</pre>
                  <Button
                    size="small"
                    onClick={() => {
                      form.setFieldsValue({ script: example.text })
                      message.info('已载入到编辑框，记得补全变量后保存')
                    }}
                  >
                    载入到编辑框
                  </Button>
                </>
              ),
            }))}
          />
          <Form.Item name="mode" label="运行方式" extra="Linux 可选每次开机执行（安装为 systemd 服务）；Windows 仅支持首次启动。">
            <Select
              options={[
                { value: 'once', label: '仅首次启动执行（推荐）' },
                { value: 'every_boot', label: 'Linux 每次开机执行' },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="script"
            label="开机指令 / 脚本"
            extra="留空表示没有默认模板。体积按渲染后的字节校验：首次启动约 14KB，每次开机约 10KB（中文每字 3 字节）。"
          >
            <Input.TextArea rows={16} spellCheck={false} style={{ fontFamily: 'monospace' }} />
          </Form.Item>
          <Form.Item label="自定义变量" extra="名称用大写字母、数字、下划线。值会随开机脚本一起写进 AWS user data，机器上的进程可以读到。">
            <VariablesEditor />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={saving}>
            保存默认模板
          </Button>
        </Form>
      </Card>
    </Space>
  )
}
