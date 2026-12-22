import { describe, expect, it } from 'vitest'
import type { GstLine } from '@/api/types'
import { bySource, byStatus, bySupplier, sumOf } from './lines'

export const line = (over: Partial<GstLine> = {}): GstLine => ({
  match: 'm1',
  status: 'Matched',
  note: false,
  supplier: 'North Textiles',
  supplier_key: 'NORTH TEXTILES',
  gstin: '27AAAPL1234C1ZE',
  number: '402',
  portal_date: '2026-08-03',
  books_date: '2026-08-04',
  portal_taxable_paise: 1000_00,
  portal_tax_paise: 50_00,
  books_taxable_paise: 1000_00,
  books_tax_paise: 50_00,
  remarks: '',
  source: 'Purchase register',
  portal_rcm: false,
  decision: null,
  needs_decision: false,
  edit: null,
  ...over,
})

const booksOnly = line({ match: 'm2', status: 'In books only - not on portal', number: 'G/277', supplier_key: 'PLACEHOLDER', portal_date: null, portal_taxable_paise: null, portal_tax_paise: null, books_tax_paise: 30_00 })

describe('totals', () => {
  it('adds a missing side as nothing and says portal minus books', () => {
    expect(sumOf([line(), booksOnly])).toEqual({ count: 2, portalTaxable: 1000_00, portalTax: 50_00, booksTaxable: 2000_00, booksTax: 80_00, difference: -30_00 })
  })

  it('lists every status in the working paper’s order, empty ones included', () => {
    const rows = byStatus([booksOnly, line()])
    expect(rows.map((r) => r.label).slice(0, 2)).toEqual(['Matched', 'Mismatch - Tax'])
    expect(rows).toHaveLength(8)
    expect(rows.find((r) => r.label === 'Matched')?.count).toBe(1)
  })

  it('groups by books source, leaving out lines that are only on the portal', () => {
    const portalOnly = line({ match: 'm3', source: '', books_tax_paise: null })
    expect(bySource([line(), portalOnly]).map((r) => [r.label, r.count])).toEqual([['Purchase register', 1]])
  })

  it('counts a supplier’s invoices on each side', () => {
    const rows = bySupplier([line(), line({ match: 'm4', portal_tax_paise: null }), booksOnly])
    expect(rows.map((r) => [r.supplier, r.portalInvoices, r.booksInvoices, r.difference])).toEqual([
      ['NORTH TEXTILES', 1, 2, -50_00],
      ['PLACEHOLDER', 0, 1, -30_00],
    ])
  })
})
