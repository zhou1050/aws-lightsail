import type { DnsmgrRecord } from '../api/client'

const DNS_LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/

function normalizeName(value?: string | null) {
  return String(value || '').trim().toLowerCase()
}

function normalizeDomain(value?: string | null) {
  return normalizeName(value).replace(/\.$/, '')
}

export function buildTargetHostname(subdomain: string, domainName: string) {
  return `${normalizeName(subdomain)}.${normalizeDomain(domainName)}`
}

// Only the subdomain part is user-defined; the managed main domain comes from dnsmgr.
export function subdomainError(value?: string | null, domainName?: string | null): string | null {
  const subdomain = normalizeName(value)
  const domain = normalizeDomain(domainName)
  if (!subdomain) return '请输入子域名'
  if (domain && (subdomain === domain || subdomain.endsWith(`.${domain}`))) return '只填子域名部分，不要带主域名'
  if (subdomain.startsWith('.') || subdomain.endsWith('.')) return '子域名不能以点开头或结尾'
  if (subdomain.split('.').some((label) => !DNS_LABEL.test(label))) {
    return '子域名每一级只能包含字母、数字和连字符，且不能以连字符开头或结尾'
  }
  if (domain && buildTargetHostname(subdomain, domain).length > 253) return '完整域名不能超过 253 个字符'
  return null
}

// Mirrors backend dnsmgr._fqdn so the page warns about the same records the server checks.
export function recordFqdn(domainName: string, recordName: string) {
  const domain = normalizeDomain(domainName)
  const name = normalizeDomain(recordName)
  if (!name || name === '@') return domain
  if (name === domain || name.endsWith(`.${domain}`)) return name
  return `${name}.${domain}`
}

export function matchingARecords(domainName: string, records: DnsmgrRecord[], fqdn: string) {
  const target = normalizeDomain(fqdn)
  return records.filter((record) => String(record.Type || '').toUpperCase() === 'A' &&
    recordFqdn(domainName, String(record.Name || '')) === target)
}

export function recordValueText(record: DnsmgrRecord) {
  return Array.isArray(record.Value) ? record.Value.join(', ') : String(record.Value || '')
}

// Split an existing hostname into the longest managed main domain and its subdomain part.
export function splitManagedHostname(
  host: string | null | undefined,
  domains: Array<{ id: number; name: string }>,
): { domainId: number; subdomain: string } | null {
  const target = normalizeDomain(host)
  if (!target) return null
  const matches = domains
    .map((domain) => ({ id: domain.id, name: normalizeDomain(domain.name) }))
    .filter((domain) => domain.name && target.endsWith(`.${domain.name}`))
    .sort((a, b) => b.name.length - a.name.length)
  if (!matches.length) return null
  return { domainId: matches[0].id, subdomain: target.slice(0, -(matches[0].name.length + 1)) }
}
