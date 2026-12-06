import { Button, Input, Popover, Select, Space, Typography } from 'antd'
import { FilterOutlined } from '@ant-design/icons'
import { useState } from 'react'
import type { FilterKey } from '../utils/instanceFilters'
export type FilterGroup = { key: FilterKey; label: string; value: string; options: { value: string; label: string; count: number }[] }
export default function ColumnFilter({ title, groups, onChange, search, onSearch, sort }: {
  title: string; groups: FilterGroup[]; onChange: (key: FilterKey, value: string) => void
  search?: string; onSearch?: (value: string) => void
  sort?: { value: string; options: { value: string; label: string }[]; onChange: (value: string) => void }
}) {
  const [optionQuery, setOptionQuery] = useState('')
  const [open, setOpen] = useState(false)
  const active = groups.some((group) => group.value !== 'all') || !!search || (sort && sort.value !== 'default')
  return <Popover trigger="click" placement="bottomLeft" open={open} onOpenChange={(value) => { setOpen(value); if (!value) setOptionQuery('') }}
    content={<div style={{ width: 290, maxWidth: 'calc(100vw - 48px)' }}>
      <Space direction="vertical" size={8} style={{ width: '100%' }}>
        {onSearch && <Input.Search aria-label={`${title}搜索`} placeholder="搜索设备名称、IP 或备注" value={search} allowClear onChange={(event) => onSearch(event.target.value)} />}
        {!!groups.length && <Input aria-label={`${title}选项搜索`} placeholder="查找筛选项" value={optionQuery} allowClear onChange={(event) => setOptionQuery(event.target.value)} />}
        <div style={{ maxHeight: '45vh', overflowY: 'auto' }}>
          {groups.map((group) => <div key={group.key} style={{ marginBottom: 8 }}>
            <Typography.Text strong>{group.label}</Typography.Text>
            <Button type={group.value === 'all' ? 'primary' : 'text'} size="small" block style={{ textAlign: 'left', marginTop: 4 }} onClick={() => onChange(group.key, 'all')}>
              全部{group.label}（{group.options.reduce((n, option) => n + option.count, 0)} 台）
            </Button>
            {group.options.filter((option) => option.label.toLowerCase().includes(optionQuery.trim().toLowerCase())).map((option) => <Button
              key={option.value} block size="small" type={group.value === option.value ? 'primary' : 'text'} disabled={!option.count && group.value !== option.value}
              style={{ textAlign: 'left', height: 'auto', whiteSpace: 'normal', padding: '4px 8px' }} onClick={() => onChange(group.key, option.value)}>
              {option.label}（{option.count} 台）
            </Button>)}
          </div>)}
        </div>
        {sort && <><Typography.Text strong>流量排序</Typography.Text><Select aria-label="流量排序" style={{ width: '100%' }} value={sort.value} options={sort.options} onChange={sort.onChange} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>余量与占比按自设门限估算；未配置或无数据排末尾。</Typography.Text></>}
        <Button size="small" block onClick={() => { groups.forEach((group) => onChange(group.key, 'all')); onSearch?.(''); sort?.onChange('default') }}>重置本列</Button>
        <Button size="small" block onClick={() => setOpen(false)}>收起</Button>
      </Space>
    </div>}>
    <Button type="text" size="small" aria-label={`${title}筛选`} style={{ padding: '0 2px', fontWeight: 600, color: active ? '#1677ff' : 'inherit' }}>
      {title} <FilterOutlined />
    </Button>
  </Popover>
}
