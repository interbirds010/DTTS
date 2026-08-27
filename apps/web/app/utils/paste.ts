export function nonEmptyPastedLines(text: string): string[] {
  return text
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map(line => line.trim())
    .filter(Boolean)
}

export function isSingleBlockPasteShortcut(event: {
  key: string
  shiftKey: boolean
  ctrlKey: boolean
  metaKey: boolean
}): boolean {
  return event.key.toLowerCase() === 'v'
    && event.shiftKey
    && (event.ctrlKey || event.metaKey)
}
