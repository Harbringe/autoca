// The lines of a bill as a grid: which columns there are, which of them this bill fills, and what a change to a line does to the
// bill's own figures.
//
// The figures printed on the bill stand until somebody changes a line. Then only the difference is carried: a line that is ₹100 more
// raises the value before GST by ₹100 and the tax by its rate, and whatever rounding the bill printed on the other lines stays as it was.

import type { InvoiceReading } from '@/api/types'

export type ReadItem = NonNullable<InvoiceReading['read']>['items'][number]

export type LineKey =
  | 'description' | 'item_code' | 'hsn_sac' | 'pack_size' | 'packing' | 'per_box' | 'batch_no' | 'boxes' | 'pieces' | 'weight' | 'quantity' | 'unit'
  | 'rate_paise' | 'discount_paise' | 'gst_rate' | 'amount_paise' | 'cgst_paise' | 'sgst_paise' | 'igst_paise' | 'total_paise'

export interface LineColumn {
  key: LineKey
  label: string
  kind: 'text' | 'count' | 'money' | 'percent'
  /** Always in the grid, whatever the bill fills. */
  core?: boolean
  /** The most characters the server keeps. */
  max?: number
  width: string
}

export const LINE_COLUMNS: LineColumn[] = [
  { key: 'description', label: 'Item', kind: 'text', core: true, max: 200, width: 'min-w-56' },
  { key: 'pack_size', label: 'Size', kind: 'text', max: 60, width: 'min-w-20' },
  { key: 'packing', label: 'Packing', kind: 'text', max: 60, width: 'min-w-28' },
  { key: 'per_box', label: 'Per box', kind: 'count', max: 20, width: 'min-w-16' },
  { key: 'boxes', label: 'Boxes', kind: 'count', max: 20, width: 'min-w-16' },
  { key: 'pieces', label: 'Pieces', kind: 'count', max: 20, width: 'min-w-16' },
  { key: 'weight', label: 'Weight', kind: 'count', max: 20, width: 'min-w-20' },
  { key: 'quantity', label: 'Qty', kind: 'count', core: true, max: 20, width: 'min-w-16' },
  { key: 'unit', label: 'Unit', kind: 'text', core: true, max: 16, width: 'min-w-16' },
  { key: 'rate_paise', label: 'Rate', kind: 'money', core: true, width: 'min-w-24' },
  { key: 'discount_paise', label: 'Discount', kind: 'money', width: 'min-w-20' },
  { key: 'gst_rate', label: 'GST %', kind: 'percent', core: true, width: 'min-w-16' },
  { key: 'amount_paise', label: 'Amount', kind: 'money', core: true, width: 'min-w-28' },
  { key: 'hsn_sac', label: 'HSN', kind: 'text', max: 8, width: 'min-w-24' },
  { key: 'item_code', label: 'Item code', kind: 'text', max: 60, width: 'min-w-24' },
  { key: 'batch_no', label: 'Batch no.', kind: 'text', max: 60, width: 'min-w-24' },
  { key: 'cgst_paise', label: 'CGST', kind: 'money', width: 'min-w-24' },
  { key: 'sgst_paise', label: 'SGST', kind: 'money', width: 'min-w-24' },
  { key: 'igst_paise', label: 'IGST', kind: 'money', width: 'min-w-24' },
  { key: 'total_paise', label: 'With GST', kind: 'money', width: 'min-w-28' },
]

const filled = (item: ReadItem, key: LineKey) => {
  const value = item[key]
  return value !== null && value !== undefined && value !== '' && value !== 0
}

/** The columns in the grid: the everyday ones, what this bill fills, and whatever the person switched on or off. */
export const columnsFor = (items: ReadItem[], chosen: Partial<Record<LineKey, boolean>>): LineColumn[] =>
  LINE_COLUMNS.filter((c) => c.key === 'description' || (chosen[c.key] ?? (!!c.core || items.some((i) => filled(i, c.key)))))

export const blankLine = (): ReadItem => ({
  description: '', read_description: '', product: '', item_code: '', pack_size: '', packing: '', per_box: '', batch_no: '', boxes: '', pieces: '', weight: '', hsn_sac: '', quantity: '', unit: '',
  rate_paise: null, amount_paise: null, gst_rate: null, gst_rate_derived: false, usual_quantity: '', remembered: false,
  discount_paise: null, cgst_paise: null, sgst_paise: null, igst_paise: null, total_paise: null,
})

/** The number in a count as typed or printed ("2,000 kg"), or null. */
export function countOf(text: string | undefined): number | null {
  const match = /\d[\d,]*(?:\.\d+)?/.exec(text ?? '')
  return match ? Number(match[0].replaceAll(',', '')) : null
}

const isBox = (unit: string | undefined) => /^(box(es)?|bx|ctns?|cartons?|cases?)$/i.test((unit ?? '').trim())

/** The boxes and pieces that go with a count, after the count, the unit or the pieces to a box was changed. */
function countsOf(line: ReadItem): Pick<ReadItem, 'boxes' | 'pieces'> {
  const count = countOf(line.quantity)
  const perBox = countOf(line.per_box)
  if (count == null || !perBox) return { boxes: line.boxes, pieces: line.pieces }
  if (isBox(line.unit)) return { boxes: String(count), pieces: String(count * perBox) }
  return line.boxes ? { boxes: count % perBox === 0 ? String(count / perBox) : '', pieces: String(count) } : { boxes: line.boxes, pieces: line.pieces }
}

export interface LineTax {
  cgst: number
  sgst: number
  igst: number
}

/** The GST a line's own rate makes on its amount, as the bill's kind of tax. */
export function lineTax(item: Pick<ReadItem, 'amount_paise' | 'gst_rate'>, interState: boolean): LineTax {
  const amount = item.amount_paise ?? 0
  const rate = item.gst_rate ?? 0
  if (interState) return { cgst: 0, sgst: 0, igst: Math.round((amount * rate) / 100) }
  const half = Math.round((amount * rate) / 200)
  return { cgst: half, sgst: half, igst: 0 }
}

/**
 * A line after a change. Its amount follows the count, rate and discount; its tax follows its amount and rate, where the bill prints the
 * tax on the line. An amount typed over keeps the count and works the rate back.
 */
export function editedLine(before: ReadItem, patch: Partial<ReadItem>, interState: boolean): ReadItem {
  const line: ReadItem = { ...before, ...patch }
  const count = countOf(line.quantity)
  if ('quantity' in patch || 'rate_paise' in patch || 'discount_paise' in patch) {
    if (count != null && line.rate_paise != null) line.amount_paise = Math.max(0, Math.round(count * line.rate_paise) - (line.discount_paise ?? 0))
  } else if ('amount_paise' in patch && line.amount_paise != null && count) {
    line.rate_paise = Math.round((line.amount_paise + (line.discount_paise ?? 0)) / count)
  }
  if ('quantity' in patch || 'unit' in patch || 'per_box' in patch) Object.assign(line, countsOf(line))
  // The short name was made from the old wording.
  if ('description' in patch && !('product' in patch)) line.product = ''
  if ('gst_rate' in patch) line.gst_rate_derived = false
  if (line.amount_paise !== before.amount_paise || line.gst_rate !== before.gst_rate) {
    const tax = lineTax(line, interState)
    for (const head of ['cgst', 'sgst', 'igst'] as const) if (before[`${head}_paise`] != null) line[`${head}_paise`] = tax[head]
    if (before.total_paise != null) line.total_paise = (line.amount_paise ?? 0) + tax.cgst + tax.sgst + tax.igst
  }
  return line
}

/** The GST the lines' own rates make, all lines together. */
export const linesTax = (items: ReadItem[], interState: boolean): LineTax =>
  items.reduce(
    (t, i) => {
      const tax = lineTax(i, interState)
      return { cgst: t.cgst + tax.cgst, sgst: t.sgst + tax.sgst, igst: t.igst + tax.igst }
    },
    { cgst: 0, sgst: 0, igst: 0 },
  )

/** What going from one set of lines to another does to the bill: the change in value before GST and in each tax. */
export function changeOf(before: ReadItem[], after: ReadItem[], interState: boolean): LineTax & { taxable: number } {
  const sum = (items: ReadItem[]) =>
    items.reduce(
      (t, i) => {
        const tax = lineTax(i, interState)
        return { taxable: t.taxable + (i.amount_paise ?? 0), cgst: t.cgst + tax.cgst, sgst: t.sgst + tax.sgst, igst: t.igst + tax.igst }
      },
      { taxable: 0, cgst: 0, sgst: 0, igst: 0 },
    )
  const [a, b] = [sum(before), sum(after)]
  return { taxable: b.taxable - a.taxable, cgst: b.cgst - a.cgst, sgst: b.sgst - a.sgst, igst: b.igst - a.igst }
}

/** The line as it is sent to be kept: every field the bill prints, within what the server keeps. */
export const lineToSend = (i: ReadItem) => ({
  description: i.description.trim().slice(0, 200),
  read_description: (i.read_description ?? '').slice(0, 200),
  item_code: (i.item_code ?? '').slice(0, 60),
  pack_size: (i.pack_size ?? '').slice(0, 60),
  packing: (i.packing ?? '').slice(0, 60),
  per_box: (i.per_box ?? '').slice(0, 20),
  batch_no: (i.batch_no ?? '').slice(0, 60),
  hsn_sac: (i.hsn_sac ?? '').replace(/\D/g, '').slice(0, 8),
  boxes: (i.boxes ?? '').slice(0, 20),
  pieces: (i.pieces ?? '').slice(0, 20),
  weight: (i.weight ?? '').slice(0, 20),
  quantity: (i.quantity ?? '').slice(0, 20),
  unit: (i.unit ?? '').slice(0, 16),
  rate_paise: i.rate_paise ?? null,
  discount_paise: i.discount_paise ?? null,
  amount_paise: i.amount_paise ?? null,
  gst_rate: i.gst_rate ?? null,
  cgst_paise: i.cgst_paise ?? null,
  sgst_paise: i.sgst_paise ?? null,
  igst_paise: i.igst_paise ?? null,
  total_paise: i.total_paise ?? null,
})
