// A return's rows on screen, and what a person types into them.

import type { Figures, SheetRow } from '@/api/queries/gstReturns'
import { parseRupees } from '@/lib/format'

/** Rows under one table number of the return: 4A and 4B are both in 4; 3.1(a) and 3.1(b) both in 3.1. */
export function groups(rows: SheetRow[]): [string, SheetRow[]][] {
  const out = new Map<string, SheetRow[]>()
  for (const row of rows) {
    const name = /^\d+(\.\d+)?/.exec(row.table)?.[0] ?? row.table
    out.set(name, [...(out.get(name) ?? []), row])
  }
  return [...out]
}

/** What is typed, as the server takes it: the whole of it, without empty boxes. Null when a box is not an amount. */
export function figuresOf(typed: Figures, edits: Record<string, string>, { belowNought = false } = {}): Figures | null {
  const out: Figures = structuredClone(typed)
  for (const [at, text] of Object.entries(edits)) {
    const cut = at.lastIndexOf('|')
    const [key, column] = [at.slice(0, cut), at.slice(cut + 1)]
    const paise = text.trim() ? parseRupees(text) : undefined
    if (paise === null || (paise !== undefined && paise < 0 && !belowNought)) return null
    const row = { ...out[key] }
    if (paise === undefined) delete row[column]
    else row[column] = paise
    if (Object.keys(row).length) out[key] = row
    else delete out[key]
  }
  return out
}
