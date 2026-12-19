// Reading a list the server pages, all of it, for a screen that searches and sorts in the browser.

import { raw } from '@/api/client'
import type { Page } from '@/api/types'

/** Pages fetched at once after the first. A few at a time: quicker than one after another, and kind to the server and an old machine. */
const PAGES_AT_ONCE = 4

/**
 * Every page of a paginated list, as one array. The first page says how many there are, and the rest are then fetched a few at a time
 * instead of one after another, so a long list waits for the slowest page of each group, not for the sum of all of them.
 */
export async function allPages<T>(path: string, query: Record<string, string | number | boolean | undefined> = {}): Promise<T[]> {
  const get = (page: number) => raw.get<Page<T>>(path, { ...query, page, page_size: 500 })
  const first = await get(1)
  const rows: T[] = [...first.results]
  if (!first.next) return rows
  const pages = Math.max(2, Math.ceil(first.count / Math.max(first.results.length, 1)))
  for (let from = 2; from <= pages; from += PAGES_AT_ONCE) {
    const group = await Promise.all(Array.from({ length: Math.min(PAGES_AT_ONCE, pages - from + 1) }, (_, i) => get(from + i)))
    for (const page of group) rows.push(...page.results)
  }
  return rows
}
