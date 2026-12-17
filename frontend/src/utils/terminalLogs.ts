export const TERMINAL_LOG_LINES = 10000
interface TextBuffer {
  length: number
  getLine: (index: number) => { translateToString: (trimRight?: boolean) => string } | undefined
}
/** Export rendered physical terminal rows, including the current screen. */
export function terminalLogSnapshot(buffer: TextBuffer) {
  let end = buffer.length
  while (end > 0 && !buffer.getLine(end - 1)?.translateToString(true)) end--
  const lines: string[] = []
  for (let index = Math.max(0, end - TERMINAL_LOG_LINES); index < end; index++) {
    lines.push(buffer.getLine(index)?.translateToString(true) ?? '')
  }
  return { text: lines.join('\n'), lines: lines.length }
}
export function terminalLogFilename(name: string, now = new Date()) {
  const safe = name.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 80) || 'server'
  return `ssh-${safe}-${now.toISOString().replace(/[:.]/g, '-')}.txt`
}
export async function copyTerminalLog(text: string) {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return }
  } catch { /* HTTP deployments and denied clipboard permissions use the fallback. */ }
  const area = document.createElement('textarea')
  const previous = document.activeElement as HTMLElement | null
  area.value = text
  area.style.cssText = 'position:fixed;left:-9999px;top:0'
  document.body.appendChild(area)
  try {
    area.select()
    if (!document.execCommand('copy')) throw new Error('无法写入剪贴板，请使用导出日志')
  } finally { area.remove(); previous?.focus() }
}
