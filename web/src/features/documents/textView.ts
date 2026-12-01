// Laying out a stored file's text for reading: JSON indented, CSV as rows, XML one element per line. Pure, so each is
// tested without a screen. Nothing here parses numbers: a figure is shown exactly as the file wrote it.

/** Extensions shown as text rather than drawn as pages. */
export const TEXT_EXTENSIONS = ['.json', '.csv', '.tsv', '.xml', '.txt', '.log', '.md', '.ofx', '.qif', '.sta', '.mt940', '.html', '.htm']

export const isTextFile = (name: string | undefined | null): boolean => {
  const lower = (name ?? '').toLowerCase()
  return TEXT_EXTENSIONS.some((ext) => lower.endsWith(ext))
}

/**
 * JSON re-indented by walking its characters, never by JSON.parse: parsing would round a long number (an account number, a
 * 17-digit amount in paise) and reorder nothing useful. Text that is not JSON comes back as it was.
 */
export function indentJson(text: string, unit = '  '): string {
  let out = ''
  let depth = 0
  let inString = false
  let escaped = false
  for (const ch of text) {
    if (inString) {
      out += ch
      if (escaped) escaped = false
      else if (ch === '\\') escaped = true
      else if (ch === '"') inString = false
      continue
    }
    if (ch === ' ' || ch === '\n' || ch === '\r' || ch === '\t') continue
    if (ch === '"') {
      inString = true
      out += ch
    } else if (ch === '{' || ch === '[') {
      depth += 1
      out += `${ch}\n${unit.repeat(depth)}`
    } else if (ch === '}' || ch === ']') {
      depth = Math.max(depth - 1, 0)
      out = out.replace(/\n\s*$/, '') // an empty object stays {}
      out += out.endsWith('{') || out.endsWith('[') ? ch : `\n${unit.repeat(depth)}${ch}`
    } else if (ch === ',') {
      out += `,\n${unit.repeat(depth)}`
    } else if (ch === ':') {
      out += ': '
    } else {
      out += ch
    }
  }
  return inString || depth !== 0 ? text : out
}

/** CSV (or TSV) as rows of cells, quotes and doubled quotes honoured, at most `limit` rows. */
export function parseDelimited(text: string, limit = 2000): { rows: string[][]; more: boolean } {
  const firstLine = text.slice(0, text.indexOf('\n') === -1 ? undefined : text.indexOf('\n'))
  const sep = (firstLine.match(/\t/g)?.length ?? 0) > (firstLine.match(/,/g)?.length ?? 0) ? '\t' : firstLine.includes(';') && !firstLine.includes(',') ? ';' : ','
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"'
        i++
      } else if (ch === '"') quoted = false
      else cell += ch
    } else if (ch === '"' && cell === '') quoted = true
    else if (ch === sep) {
      row.push(cell)
      cell = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
      if (rows.length > limit) return { rows: rows.slice(0, limit), more: true }
    } else cell += ch
  }
  if (cell !== '' || row.length) {
    row.push(cell)
    rows.push(row)
  }
  return { rows: rows.slice(0, limit), more: rows.length > limit }
}

/** XML written on one long line (as some exports are) broken to one element per line; already-laid-out XML is left alone. */
export function tidyXml(text: string, unit = '  '): string {
  const lines = text.split('\n').length
  if (lines > 1 && text.length / lines < 400) return text
  let depth = 0
  const parts = text.replace(/>\s*</g, '>\n<').split('\n')
  return parts
    .map((part) => {
      const line = part.trim()
      if (line.startsWith('</')) depth = Math.max(depth - 1, 0)
      const out = unit.repeat(depth) + line
      if (/^<[^!?/][^>]*>$/.test(line) && !line.endsWith('/>')) depth += 1
      return out
    })
    .join('\n')
}

/** "1,234 bytes", "56.7 KB", "8.9 MB". */
export function sizeWords(bytes: number): string {
  if (bytes < 1024) return `${bytes.toLocaleString('en-IN')} bytes`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
