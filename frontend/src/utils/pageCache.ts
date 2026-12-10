// Session-only display cache. Never use these values as authority for mutations.
const ROOT = 'nodekeeper:page-cache:'
const PREFIX = ROOT + 'v2:'
export const PAGE_CACHE_MAX_AGE = 24 * 60 * 60 * 1000
interface Cached<T> { value: T; savedAt: number }
const key = (owner: number, resource: string) => `${PREFIX}${owner}:${resource}`
const storage = () => { try { return window.sessionStorage } catch { return null } }

export function readPageCache<T>(owner: number | undefined, resource: string): Cached<T> | null {
  if (owner == null) return null
  try {
    const session = storage()
    if (!session) return null
    for (let i = session.length - 1; i >= 0; i--) {
      const name = session.key(i)
      if (name?.startsWith(ROOT) && !name.startsWith(PREFIX)) session.removeItem(name)
    }
    const raw = session.getItem(key(owner, resource))
    if (!raw) return null
    const result = JSON.parse(raw)
    if (!result || !Object.prototype.hasOwnProperty.call(result, 'value') || !Number.isFinite(result.savedAt)
      || Date.now() - result.savedAt > PAGE_CACHE_MAX_AGE || result.savedAt > Date.now() + 60000) return null
    return result as Cached<T>
  } catch { return null }
}

export function writePageCache<T>(owner: number | undefined, resource: string, value: T): void {
  if (owner == null) return
  let displayValue: unknown = value
  if (Array.isArray(value) && resource === 'instances') {
    displayValue = value.map((item) => {
      const { startup_script, startup_variables, ...display } = item
      return display
    })
  } else if (Array.isArray(value) && resource === 'panel-nodes') {
    displayValue = value.map(({ id, type, name, host, available_status, traffic_bytes, enabled }) =>
      ({ id, type, name, host, available_status, traffic_bytes, enabled }))
  }
  try { storage()?.setItem(key(owner, resource), JSON.stringify({ value: displayValue, savedAt: Date.now() })) } catch { /* caching is optional */ }
}

export function clearPageCache(): void {
  try {
    const session = storage()
    if (!session) return
    for (let i = session.length - 1; i >= 0; i--) {
      const name = session.key(i)
      if (name?.startsWith(ROOT)) session.removeItem(name)
    }
  } catch { /* storage can be disabled */ }
}
