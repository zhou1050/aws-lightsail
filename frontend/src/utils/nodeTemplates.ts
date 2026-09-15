import type { SniEntry, V2Node } from '../api/client'

export function isTemplateNode(node: V2Node) {
  return Boolean(node.is_template || (
    Array.isArray(node.tags) && node.tags.includes('template') && !node.show
  ))
}

export function templateBlockReason(node: V2Node): string | null {
  const error = node.config_health?.issues.find((issue) => issue.severity === 'error')
  return error ? `${error.message} ${error.fix}` : null
}

export function templateOptions(nodes: V2Node[]) {
  return nodes.filter(isTemplateNode).map((node) => {
    const reason = templateBlockReason(node)
    return {
      value: node.id,
      disabled: Boolean(reason),
      label: `${node.name} (#${node.id}) · ${node.protocol || '-'} / ${node.network || '协议内置'} / TLS ${node.tls ?? '-'} · ${templateRequirementText(node)}${reason ? ` · 不可用：${reason}` : ''}`,
    }
  })
}

export function templateLaunchFields(node?: V2Node) {
  return {
    domain: Boolean(node?.template_requirements?.needs_domain),
    sni: Boolean(node?.template_requirements?.needs_reality_sni),
  }
}

// Wording follows the backend template_requirements flags only; protocol rules stay server-side.
export function templateRequirementText(node?: V2Node) {
  const fields = templateLaunchFields(node)
  const parts = [
    ...(fields.sni ? ['开通时需选择 REALITY SNI'] : []),
    ...(fields.domain ? ['开通时需填写实例域名'] : []),
  ]
  return parts.length ? parts.join('，') : '无需额外域名或 SNI'
}

export const templateSniRules = [{ required: true, message: '请选择一个未占用的合格 SNI' }]

export function availableTemplateSni(entries: SniEntry[]) {
  return entries.filter((entry) => entry.qualified && entry.bound_node_id == null)
}
