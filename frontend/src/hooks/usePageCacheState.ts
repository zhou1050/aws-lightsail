import { useCallback, useEffect, useRef, useState, type SetStateAction } from 'react'
import { readPageCache, writePageCache } from '../utils/pageCache'

export function usePageCacheState<T>(owner: number | undefined, resource: string, fallback: T) {
  const scope = `${owner}:${resource}`
  const initial = () => {
    const cached = readPageCache<T>(owner, resource)
    return { scope, value: cached ? cached.value : fallback, ready: !!cached }
  }
  const [record, setRecord] = useState(initial)
  const active = useRef<string | null>(scope)
  const fallbackRef = useRef(fallback)
  const current = record.scope === scope ? record : initial()
  useEffect(() => {
    active.current = scope
    setRecord((previous) => previous.scope === scope ? previous : initial())
    return () => { active.current = null }
  }, [scope])
  const setValue = useCallback((update: SetStateAction<T>) => {
    if (active.current !== scope) return
    setRecord((previous) => {
      const old = previous.scope === scope ? previous.value : readPageCache<T>(owner, resource)?.value ?? fallbackRef.current
      const value = typeof update === 'function' ? (update as (old: T) => T)(old) : update
      writePageCache(owner, resource, value)
      return { scope, value, ready: true }
    })
  }, [owner, resource, scope])
  return [current.value, setValue, current.ready] as const
}
