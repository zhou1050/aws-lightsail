import type { SniEntry, V2Node } from '../api/client'

type SniLabelSource = Pick<SniEntry, 'domain' | 'note'>

export function sniLabel(entry: SniLabelSource) {
  const note = entry.note?.trim()
  return note ? `${note} · ${entry.domain}` : entry.domain
}

// Search covers only note and domain, never the occupancy suffix.
export function sniSearchText(entry: SniLabelSource) {
  return `${entry.note?.trim() || ''} ${entry.domain}`.toLowerCase()
}

export function filterSniOption(input: string, option?: { searchText?: string }) {
  const keyword = input.trim().toLowerCase()
  return !keyword || Boolean(option?.searchText?.includes(keyword))
}

// Option value is the entry ID; dest/server_name are always filled from entry.domain, never the label.
export function sniEntryOption(entry: SniEntry) {
  return { value: entry.id, label: sniLabel(entry), searchText: sniSearchText(entry) }
}

export function sniOptions(entries: SniEntry[], nodes: V2Node[], nodeId?: number) {
  return entries.filter((entry) => entry.qualified).map((entry) => {
    const occupied = entry.bound_node_id != null &&
      (entry.bound_node_type !== 'v2node' || entry.bound_node_id !== nodeId)
    const owner = nodes.find((node) => node.id === entry.bound_node_id)
    const option = sniEntryOption(entry)
    return {
      ...option,
      disabled: occupied,
      label: `${option.label}${occupied ? ` · 已被 ${owner?.name || entry.bound_node_type} #${entry.bound_node_id} 占用` : ''}`,
    }
  })
}

export function fillSni(tls: Record<string, unknown>, entry: SniEntry) {
  return { ...tls, dest: entry.domain, server_name: entry.domain }
}

type NodeApi = {
  get: (url: string) => Promise<{ data: { nodes: V2Node[] } }>
  post: (url: string, data?: unknown) => Promise<{ data: { id?: number } }>
  patch: (url: string, data: unknown) => Promise<unknown>
}

// Save the form first, then reuse the SNI API's qualification, conflict and release logic.
export async function saveNodeWithSni(
  api: NodeApi,
  payload: Record<string, unknown>,
  nodeId: number | undefined,
  entry: SniEntry | undefined,
  onCreated: (node: V2Node | null) => void,
) {
  if (entry) {
    if (!entry.qualified) throw new Error('所选 SNI 已不合格，请重新选择')
    if (payload.protocol !== 'vless' || Number(payload.tls) !== 2) {
      throw new Error('SNI 库绑定仅适用于 VLESS + REALITY')
    }
    if (entry.bound_node_id != null &&
        (entry.bound_node_type !== 'v2node' || entry.bound_node_id !== nodeId)) {
      throw new Error('所选 SNI 已被其它节点占用，请重新选择')
    }
    payload = { ...payload, tls_settings: fillSni(
      (payload.tls_settings || {}) as Record<string, unknown>, entry,
    ) }
  }
  let savedId = nodeId
  if (nodeId !== undefined) {
    await api.patch(`/integrations/xiaov2board/v2nodes/${nodeId}`, payload)
  } else {
    const before = entry ? (await api.get('/integrations/xiaov2board/nodes')).data.nodes : []
    const created = await api.post('/integrations/xiaov2board/v2nodes', payload)
    if (entry) {
      // /save returns data=true, not an ID; use the same before/after identity checks as templates.
      onCreated(null)
      try {
        const after = (await api.get('/integrations/xiaov2board/nodes')).data.nodes
        const beforeIds = new Set(before.map((node) => node.id))
        const candidates = after.filter((node) => node.type === 'v2node' &&
          !beforeIds.has(node.id) && node.name === payload.name && node.host === payload.host &&
          String(node.port) === String(payload.port))
        if (candidates.length !== 1) throw new Error('无法唯一识别新节点 ID')
        savedId = candidates[0].id
        onCreated(candidates[0])
      } catch {
        throw new Error('节点已创建，但无法确认新节点 ID，SNI 未绑定。请刷新节点列表后编辑该节点，不要重复创建。')
      }
    } else {
      savedId = created.data.id
    }
  }
  if (entry && savedId !== undefined) {
    try {
      await api.post(`/sni/${entry.id}/bind`, { node_id: savedId, node_type: 'v2node', takeover: false })
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      throw new Error(`节点 #${savedId} 已保存，但 SNI 绑定失败：${typeof detail === 'string' ? detail : '请刷新 SNI 后重试绑定'}`)
    }
  }
}
