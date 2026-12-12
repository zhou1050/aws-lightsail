/** Conservative UI suggestion; never claim arbitrary scripts are non-interactive. */
export function suggestsInteractive(command: string): boolean {
  return /(?:^|[;\n])\s*(?:sudo\s+)?read\b/m.test(command)
    || /\b(?:bash|sh)\s+<\(\s*(?:curl|wget)\b/.test(command)
    || /\b(?:bash|sh)\b[^\n]*\b(?:install|setup)[^\n]*\.sh\b/i.test(command)
}
