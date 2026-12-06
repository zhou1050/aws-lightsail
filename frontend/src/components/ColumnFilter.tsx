import { Button, Input, Menu, Popover } from 'antd'
import { FilterOutlined, SearchOutlined } from '@ant-design/icons'
import { useState } from 'react'
import './ColumnFilter.css'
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
  const showOptionSearch = groups.some((group) => group.options.length > 8)
  const optionLabel = (label: string, count: number) => <span className="instance-filter-option">
    <span className="instance-filter-option-name" title={label}>{label}</span>
    <span className="instance-filter-option-count">（{count} 台）</span>
  </span>
  const items = groups.flatMap((group) => [
    { key: `${group.key}:all`, label: optionLabel('全部', group.options.reduce((n, option) => n + option.count, 0)) },
    ...group.options.filter((option) => option.label.toLowerCase().includes(optionQuery.trim().toLowerCase())).map((option) => ({
      key: `${group.key}:${option.value}`, label: optionLabel(option.label, option.count), disabled: !option.count && group.value !== option.value,
    })),
  ])
  return <Popover overlayClassName="instance-filter-popup" trigger="click" placement="bottomLeft" open={open} onOpenChange={(value) => { setOpen(value); if (!value) setOptionQuery('') }}
    content={<div style={{ width: 360, maxWidth: 'calc(100vw - 48px)' }}>
      {onSearch && <Input size="small" aria-label={`${title}搜索`} placeholder="搜索名称、IP 或备注，回车收起" value={search} allowClear onChange={(event) => onSearch(event.target.value)} onPressEnter={() => setOpen(false)} />}
      {showOptionSearch && <Input size="small" aria-label={`${title}选项搜索`} placeholder="查找选项" value={optionQuery} allowClear onChange={(event) => setOptionQuery(event.target.value)} style={{ marginBottom: 4 }} />}
      {!!groups.length && <Menu aria-label={`${title}选项`} style={{ border: 0, maxHeight: '45vh', overflowY: 'auto' }}
        selectedKeys={groups.map((group) => `${group.key}:${group.value}`)} items={items}
        onClick={({ key }) => { const split = key.indexOf(':'); onChange(key.slice(0, split) as FilterKey, key.slice(split + 1)); setOpen(false) }} />}
      {sort && <Menu aria-label="流量排序" style={{ border: 0 }} selectedKeys={[sort.value]} items={sort.options.map((option) => ({ key: option.value, label: option.label }))}
        onClick={({ key }) => { sort.onChange(key); setOpen(false) }} />}
    </div>}>
    <Button type="text" size="small" aria-label={`${title}筛选`} style={{ padding: '0 2px', fontWeight: 600, color: active ? '#1677ff' : 'inherit' }}>
      {title} {onSearch ? <SearchOutlined /> : <FilterOutlined />}
    </Button>
  </Popover>
}
