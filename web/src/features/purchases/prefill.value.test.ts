import { describe, expect, it } from 'vitest'
import type { InvoiceReading } from '@/api/types'
import { failedChecks, prefillFromReading, readTotal, withValueFromLines } from './prefill'

type Read = NonNullable<InvoiceReading['read']>
const line = (amount_paise: number | null) => ({ description: 'Sample', amount_paise, gst_rate: null })
const read = (over: object) =>
  ({ taxable_paise: null, cgst_paise: 0, sgst_paise: 0, igst_paise: 0, cess_paise: 0, round_off_paise: 0, total_paise: null, details: {}, items: [], ...over }) as unknown as Read
const four = [17_900_000, 34_950_000, 16_245_000, 27_892_000].map(line)

describe('a bill read with no value before GST', () => {
  it('takes the lines’ total, and the rate its tax comes to even when that is not a usual one', () => {
    const { read: r, added } = withValueFromLines(read({ cgst_paise: 4_849_350, sgst_paise: 4_849_350, items: four }))
    expect([r.taxable_paise, added]).toEqual([96_987_000, true])
    expect(r.items!.map((i) => [i.gst_rate, i.gst_rate_derived])).toEqual(four.map(() => [10, true]))
  })

  it('treats a value of 0 as none', () => {
    expect(withValueFromLines(read({ taxable_paise: 0, items: four })).read.taxable_paise).toBe(96_987_000)
  })

  it('is left alone when a line has no amount, or a value was read', () => {
    expect(withValueFromLines(read({ items: [line(100), line(null)] })).added).toBe(false)
    expect(withValueFromLines(read({ taxable_paise: 500, items: four })).read.taxable_paise).toBe(500)
  })
})

describe('a bill with a value but no GST rate on its lines', () => {
  it('gives the lines the rate the tax comes to, and says when it is not a usual one', () => {
    const at = (igst_paise: number, items = [line(600_000), line(400_000)]) => withValueFromLines(read({ taxable_paise: 1_000_000, igst_paise, items }))
    expect([at(180_000).read.items![0]!.gst_rate, at(180_000).oddRate, at(180_000).added]).toEqual([18, undefined, false])
    expect([at(90_000).read.items![1]!.gst_rate, at(90_000).oddRate]).toEqual([9, 9])
    // Lines that do not make the value say nothing about its rate.
    expect(at(90_000, [line(600_000)]).read.items![0]!.gst_rate).toBeNull()
  })
})

describe('the alert that no value was found', () => {
  const reading = (items: object[]) =>
    ({ checks: [{ name: 'amounts_found', ok: false, detail: 'x' }, { name: 'gstin', ok: false, detail: 'y' }], read: read({ total_paise: 500, items }) }) as unknown as InvoiceReading
  it('goes once the lines give it, and stays when they cannot', () => {
    expect(failedChecks(reading([line(500)])).map((c) => c.name)).toEqual(['gstin'])
    expect(failedChecks(reading([])).map((c) => c.name)).toEqual(['amounts_found', 'gstin'])
  })
})

describe('a sale whose extra charge is also one of its lines', () => {
  const sale = (items: object[]) =>
    ({ kind: 'SALES', document: 'd1', suggested_party: null, checks: [], read: read({ taxable_paise: 1_000_000, other_charges_paise: 50_000, total_paise: 1_050_000, items }) }) as unknown as InvoiceReading

  it('books the charge once, in the value', () => {
    expect(prefillFromReading(sale([line(1_000_000), line(50_000)]))!.taxablePaise).toBe(1_050_000)
  })

  it('keeps the value read when the lines do not have it', () => {
    expect(prefillFromReading(sale([line(1_000_000)]))!.taxablePaise).toBe(1_000_000)
  })
})

describe('a bill read with a total and its GST but no value', () => {
  it('takes the total less the GST when there are no lines, or the lines carry the GST', () => {
    const gst = { cgst_paise: 90_000, sgst_paise: 90_000, total_paise: 1_180_000 }
    for (const items of [[], [line(590_000), line(590_000)], [line(500_000), line(null)]]) {
      const got = withValueFromLines(read({ ...gst, items }))
      expect([got.read.taxable_paise, got.added, got.fromTotal]).toEqual([1_000_000, true, true])
    }
    // Lines that make the value are its value.
    expect(withValueFromLines(read({ ...gst, items: [line(1_000_000)] })).fromTotal).toBeUndefined()
  })
})

describe('what a reading comes to', () => {
  it('is the printed total, or with none printed, the lines and the tax', () => {
    expect(readTotal(read({ total_paise: 500 }))).toBe(500)
    expect(readTotal(read({ cgst_paise: 4_849_350, sgst_paise: 4_849_350, items: four }))).toBe(106_685_700)
    expect(readTotal(read({}))).toBeNull()
  })
})
