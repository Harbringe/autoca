// The totals of the reconciliation screen, over the same lines the Excel working paper lists. Portal
// minus books, as the paper has it; a side a line does not have adds nothing.

import type { GstLine, GstLineStatus } from '@/api/types'

/** The order the working paper lists statuses in (gst/lines.py `STATUSES`). */
export const STATUSES: readonly GstLineStatus[] = [
  'Matched',
  'Mismatch - Tax',
  'Mismatch - Taxable (tax OK)',
  'To confirm',
  'On portal only - not in books',
  'On portal only - prior period',
  'On portal only - after books cut-off',
  'In books only - not on portal',
]

export type Tone = 'good' | 'warn' | 'bad' | 'plain'

export const toneOf = (status: string): Tone => {
  if (status === 'Matched') return 'good'
  if (status === 'Mismatch - Taxable (tax OK)' || status === 'To confirm') return 'warn'
  if (status === 'On portal only - prior period' || status === 'On portal only - after books cut-off') return 'warn'
  return 'bad'
}

export interface Totals {
  count: number
  portalTaxable: number
  portalTax: number
  booksTaxable: number
  booksTax: number
  /** Portal tax minus books tax. */
  difference: number
}

export function sumOf(lines: readonly GstLine[]): Totals {
  const add = (pick: (l: GstLine) => number | null) => lines.reduce((total, l) => total + (pick(l) ?? 0), 0)
  const portalTax = add((l) => l.portal_tax_paise)
  const booksTax = add((l) => l.books_tax_paise)
  return {
    count: lines.length,
    portalTaxable: add((l) => l.portal_taxable_paise),
    portalTax,
    booksTaxable: add((l) => l.books_taxable_paise),
    booksTax,
    difference: portalTax - booksTax,
  }
}

export type Group = Totals & { label: string }

export const byStatus = (lines: readonly GstLine[]): Group[] =>
  STATUSES.map((status) => ({ label: status, ...sumOf(lines.filter((l) => l.status === status)) }))

export function bySource(lines: readonly GstLine[]): Group[] {
  const names = [...new Set(lines.map((l) => l.source).filter(Boolean))].sort()
  return names.map((name) => ({ label: name, ...sumOf(lines.filter((l) => l.source === name)) }))
}

export interface SupplierTotals {
  supplier: string
  portalInvoices: number
  booksInvoices: number
  portalTax: number
  booksTax: number
  difference: number
}

export function bySupplier(lines: readonly GstLine[]): SupplierTotals[] {
  const names = [...new Set(lines.map((l) => l.supplier_key))].sort()
  return names.map((supplier) => {
    const own = lines.filter((l) => l.supplier_key === supplier)
    const totals = sumOf(own)
    return {
      supplier,
      portalInvoices: own.filter((l) => l.portal_tax_paise !== null).length,
      booksInvoices: own.filter((l) => l.books_tax_paise !== null).length,
      portalTax: totals.portalTax,
      booksTax: totals.booksTax,
      difference: totals.difference,
    }
  })
}
