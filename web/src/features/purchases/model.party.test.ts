import { describe, expect, it } from 'vitest'
import type { InvoiceReading } from '@/api/types'
import { buildItems } from './model'

const reading = (over: object) =>
  ({
    id: 'r1', kind: '', status: 'OPEN', document: 'd1', filename: 'IMG_0001.jpg', proved: false, checks: [], created_at: '2026-12-01T00:00:00Z',
    bill: null, attention: '', unreadable_reason: '', auto_booked: false,
    read: { supplier_name: '', buyer_name: '', suggested_kind: '', supplier_address: '', unsure: [], rejected: [] },
    ...over,
  }) as unknown as InvoiceReading

const party = (over: object) => buildItems([reading(over)], [])[0]!.party

describe('the party shown for an invoice not yet booked', () => {
  it('is never the name of the file', () => {
    expect(party({})).toBe('Name not read')
    expect(party({ read: null })).toBe('Name not read')
  })

  it('is whichever name was read when it is not yet known which side the client is', () => {
    expect(party({ read: { supplier_name: '', buyer_name: 'vimal traders', suggested_kind: '', unsure: [], rejected: [] } })).toBe('Vimal Traders')
  })
})
