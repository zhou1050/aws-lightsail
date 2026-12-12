export type Widths = Record<string, number>
export const clampWidth = (value: number, min = 80) => Math.min(800, Math.max(min, Math.round(value)))
export function parseWidths(raw: string | null): Widths {
  try {
    const data = JSON.parse(raw || '{}')
    if (!data || typeof data !== 'object' || Array.isArray(data)) return {}
    return Object.fromEntries(Object.entries(data).filter(([key, value]) => /^[a-z][a-z0-9_-]*$/i.test(key) && typeof value === 'number' && Number.isFinite(value)).map(([key, value]) => [key, clampWidth(value as number)]))
  } catch { return {} }
}
