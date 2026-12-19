import { describe, expect, it } from 'vitest'
import { blankLine, changeOf, columnsFor, countOf, editedLine, type ReadItem } from './billLines'
import { detailsToSend, detailsToShow } from './billDetails'

const line = (over: Partial<ReadItem>): ReadItem => ({ ...blankLine(), ...over })

describe('the lines of a bill', () => {
  it('shows the everyday columns, what the bill fills, and what the person chose', () => {
    const keys = (chosen = {}) => columnsFor([line({ batch_no: 'B1', cgst_paise: 0 })], chosen).map((c) => c.key)
    expect(keys()).toEqual(['description', 'quantity', 'unit', 'rate_paise', 'gst_rate', 'amount_paise', 'batch_no'])
    expect(keys({ batch_no: false, hsn_sac: true })).toEqual(['description', 'quantity', 'unit', 'rate_paise', 'gst_rate', 'amount_paise', 'hsn_sac'])
  })

  it('reads the number in a count as printed', () => {
    expect(countOf('2,000 kg')).toBe(2000)
    expect(countOf('12.5')).toBe(12.5)
    expect(countOf('')).toBeNull()
  })

  it('works the amount out from the count, rate and discount, and the printed tax from the amount', () => {
    const before = line({ quantity: '2', rate_paise: 10_000, amount_paise: 20_000, gst_rate: 18, cgst_paise: 1800, sgst_paise: 1800, total_paise: 23_600 })
    const after = editedLine(before, { quantity: '3', discount_paise: 5_000 }, false)
    expect(after).toMatchObject({ amount_paise: 25_000, cgst_paise: 2250, sgst_paise: 2250, igst_paise: null, total_paise: 29_500 })
  })

  it('works the rate back when the amount is typed over', () => {
    expect(editedLine(line({ quantity: '4', rate_paise: 100, amount_paise: 400 }), { amount_paise: 1000 }, false).rate_paise).toBe(250)
  })

  it('leaves the figures alone when only words change', () => {
    const before = line({ quantity: '3', rate_paise: 3333, amount_paise: 10_000 })
    expect(editedLine(before, { description: 'Oil' }, false)).toMatchObject({ amount_paise: 10_000, rate_paise: 3333 })
  })

  it('carries only the difference to the bill', () => {
    const items = [line({ amount_paise: 10_000, gst_rate: 5 }), line({ amount_paise: 7_777, gst_rate: 5 })]
    expect(changeOf(items, [line({ amount_paise: 20_000, gst_rate: 5 }), items[1]!], false)).toEqual({ taxable: 10_000, cgst: 250, sgst: 250, igst: 0 })
    expect(changeOf(items, [items[0]!], true)).toEqual({ taxable: -7_777, cgst: 0, sgst: 0, igst: -389 })
  })
})

describe('the other details of a bill', () => {
  it('shows dates the Indian way round and sends them back as stored', () => {
    const shown = detailsToShow({ po_date: '2026-09-20', currency: 'INR', vehicle_no: 'MH12', reverse_charge: 'yes', freight_paise: 100 })
    expect(shown).toEqual({ po_date: '20-09-2026', vehicle_no: 'MH12' })
    expect(detailsToSend({ ...shown, notes: '  ', due_date: '01-01-2027' })).toEqual({ po_date: '2026-09-20', vehicle_no: 'MH12' })
  })
})
