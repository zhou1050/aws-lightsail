import { MinusCircleOutlined, PlusOutlined } from '@ant-design/icons'
import { Button, Form, Input, Space } from 'antd'

export interface VariableRow {
  name?: string
  value?: string
}

export const variablesToRows = (variables?: Record<string, string> | null): VariableRow[] =>
  Object.entries(variables || {}).map(([name, value]) => ({ name, value }))

export const rowsToVariables = (rows?: VariableRow[]): Record<string, string> => {
  const out: Record<string, string> = {}
  for (const row of rows || []) {
    const name = (row?.name || '').trim()
    if (name) out[name] = row?.value ?? ''
  }
  return out
}

/** 一组「变量名 = 值」输入行；放在 Form 里，字段名默认 variable_rows。 */
export default function VariablesEditor({ name = 'variable_rows' }: { name?: string }) {
  return (
    <Form.List name={name}>
      {(fields, { add, remove }) => (
        <>
          {fields.map((field) => (
            <Space key={field.key} align="baseline" style={{ display: 'flex', marginBottom: 8 }} wrap>
              <Form.Item
                name={[field.name, 'name']}
                rules={[{ pattern: /^[A-Z][A-Z0-9_]{0,39}$/, message: '大写字母、数字、下划线，字母开头' }]}
                style={{ marginBottom: 0 }}
              >
                <Input placeholder="变量名，如 R7_URL" style={{ width: 200 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'value']} style={{ marginBottom: 0 }}>
                <Input placeholder="值" style={{ width: 420, maxWidth: '100%' }} />
              </Form.Item>
              <MinusCircleOutlined onClick={() => remove(field.name)} aria-label="删除变量" />
            </Space>
          ))}
          <Button type="dashed" icon={<PlusOutlined />} onClick={() => add()}>
            添加变量
          </Button>
        </>
      )}
    </Form.List>
  )
}
