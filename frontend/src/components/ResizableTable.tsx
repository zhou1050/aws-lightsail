import { Button, Space, Table, Typography } from 'antd'
import type { TableProps } from 'antd'
import { useState, type ThHTMLAttributes, type PointerEvent } from 'react'
import { clampWidth, parseWidths, type Widths } from '../utils/columnWidths'

interface HeaderProps extends ThHTMLAttributes<HTMLTableCellElement> {
  resizeLabel?: string
  resizeWidth?: number
  resizeMinimum?: number
  resizeDefault?: number
  resizeColumn?: (width: number) => void
}
function HeaderCell({ resizeLabel, resizeWidth, resizeMinimum = 80, resizeDefault, resizeColumn, children, ...props }: HeaderProps) {
  const start = (event: PointerEvent<HTMLSpanElement>) => {
    if (!resizeColumn || !resizeWidth) return
    event.preventDefault(); event.stopPropagation()
    const handle = event.currentTarget, initialX = event.clientX, initialWidth = resizeWidth
    handle.setPointerCapture(event.pointerId)
    const move = (e: globalThis.PointerEvent) => { resizeColumn(clampWidth(initialWidth + e.clientX - initialX, resizeMinimum)) }
    const finish = () => {
      handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', finish); handle.removeEventListener('pointercancel', finish); handle.removeEventListener('lostpointercapture', finish)
    }
    handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', finish); handle.addEventListener('pointercancel', finish); handle.addEventListener('lostpointercapture', finish)
  }
  return <th {...props}>{children}{resizeColumn && <span role="separator" aria-label={`调整${resizeLabel}列宽`} aria-orientation="vertical"
    aria-valuenow={resizeWidth} aria-valuemin={resizeMinimum} aria-valuemax={800} tabIndex={0} className="column-resize-handle"
    onPointerDown={start} onClick={(e) => { e.preventDefault(); e.stopPropagation() }}
    onDoubleClick={(e) => { e.stopPropagation(); resizeColumn(resizeDefault || 120) }}
    onKeyDown={(e) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(e.key)) return
      e.preventDefault(); e.stopPropagation()
      resizeColumn(e.key === 'Home' ? resizeDefault || 120 : clampWidth((resizeWidth || 120) + (e.key === 'ArrowLeft' ? -10 : 10), resizeMinimum))
    }} title="拖动调整列宽；双击恢复此列，方向键微调" />}</th>
}
const components = { header: { cell: HeaderCell } }
const labels: Record<string, string> = { name: '名称', region: '地区', state: '状态', hardware: '配置', ip: '公网 IP', login: '登录状态', firewall: '防火墙', used: '本月已用', monthly: '月总流量', policy: '门限 / 策略', monitor: '实例 / 节点联动', actions: '操作' }

export default function ResizableTable<T extends object>({ storageKey, ...props }: TableProps<T> & { storageKey: string }) {
  const [saved, setSaved] = useState<{ key: string; widths: Widths }>(() => {
    try { return { key: storageKey, widths: parseWidths(localStorage.getItem(storageKey)) } } catch { return { key: storageKey, widths: {} } }
  })
  const widths = saved.key === storageKey ? saved.widths : {}
  const update = (key: string, value: number) => setSaved((old) => {
    const next = { ...(old.key === storageKey ? old.widths : {}), [key]: value }
    try { localStorage.setItem(storageKey, JSON.stringify(next)) } catch { /* optional preference */ }
    return { key: storageKey, widths: next }
  })
  const columns = (props.columns || []).map((column, index) => {
    const key = String(column.key || ('dataIndex' in column ? column.dataIndex : '') || index)
    const base = typeof column.width === 'number' ? column.width : 140
    const min = key === 'actions' ? 235 : 80
    const width = clampWidth(widths[key] ?? base, min)
    return { ...column, width, ellipsis: { showTitle: true }, onHeaderCell: () => ({
      resizeLabel: labels[key] || key, resizeWidth: width, resizeDefault: base, resizeMinimum: min,
      resizeColumn: (value: number) => update(key, value),
    } as HeaderProps) }
  })
  return <>
    <Space wrap style={{ marginBottom: 6 }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>拖动表头右边缘调整列宽</Typography.Text>
      <Button size="small" type="link" onClick={() => { setSaved({ key: storageKey, widths: {} }); try { localStorage.removeItem(storageKey) } catch { /* optional preference */ } }}>恢复默认列宽</Button>
    </Space>
    <Table<T> {...props} components={components} columns={columns} tableLayout="fixed" scroll={{ ...props.scroll, x: columns.reduce((sum, col) => sum + col.width, 40) }} />
  </>
}
