// The starting values of the voucher form, from what was read off an uploaded invoice or from a bill already booked.
// Nothing is booked from here: the person sees every field, changes what is wrong, and presses Save.

import type { BillDetail, InvoiceReading } from '@/api/types'
import { blankLine } from '@/features/bills/billLines'
import type { Charges, ReceiptFacts, VoucherPrefill } from '@/features/bills/VoucherForm'
import { normaliseName } from '@/lib/names'
import { isPurchaseSide, NOT_A_HEAD } from '@/lib/vouchers'

type Read = NonNullable<InvoiceReading['read']>

/** The usual GST rates, as the reader knows them (GST_SLABS in ledger/invoice_reader.py). */
const SLABS = [0.1, 0.25, 1, 1.5, 3, 5, 6, 7.5, 12, 14, 18, 28, 40]

/**
 * A reading with no value before GST has its lines added up, and lines with no GST rate are given the one the bill's tax comes to. The
 * reader does this itself now; this is for what was read before it did. Left alone unless every line has an amount and they make the value.
 * `oddRate` is that rate when it is no usual one: a misread figure, or lines at different rates.
 */
export function withValueFromLines(read: Read): { read: Read; added: boolean; fromTotal?: boolean; oddRate?: number } {
  const items = read.items ?? []
  const value = items.reduce((sum, i) => sum + (i.amount_paise ?? 0), 0)
  const added = !read.taxable_paise
  // No lines that make it, or lines written with the GST in them: the value is the total less the GST and what is charged beside it.
  const tax = read.cgst_paise + read.sgst_paise + read.igst_paise + read.cess_paise
  const rest = (read.total_paise ?? 0) - tax - read.round_off_paise - (read.tcs_paise ?? 0) - (read.other_charges_paise ?? 0)
  const linesNoGood = value <= 0 || items.some((i) => i.amount_paise == null) || Math.abs(value - (read.total_paise ?? 0)) < 100
  if (added && read.total_paise != null && tax > 0 && rest > 0 && linesNoGood) return { read: { ...read, taxable_paise: rest }, added: true, fromTotal: true }
  if (value <= 0 || items.some((i) => i.amount_paise == null) || (!added && Math.abs(value - read.taxable_paise!) > 100)) return { read, added: false }
  const percent = ((read.cgst_paise + read.sgst_paise + read.igst_paise) * 100) / value
  const half = Math.round(percent * 2) / 2
  const slab = SLABS.reduce((best, s) => (Math.abs(s - percent) < Math.abs(best - percent) ? s : best))
  const rate = half && Math.abs(half - percent) <= 0.05 ? half : Math.abs(slab - percent) <= 0.25 ? slab : null
  const fill = !!rate && percent > 0 && items.every((i) => i.gst_rate == null)
  const rated = fill ? items.map((i) => ({ ...i, gst_rate: rate, gst_rate_derived: true })) : items
  return { read: { ...read, taxable_paise: added ? value : read.taxable_paise, items: rated }, added, oddRate: fill && !SLABS.includes(rate) ? rate : undefined }
}

/** What a reading comes to: the printed total, or with none printed, the value and the tax and charges beside it. Null when unknown. */
export function readTotal(read: Read | null | undefined): number | null {
  if (!read) return null
  if (read.total_paise != null) return read.total_paise
  const value = withValueFromLines(read).read.taxable_paise
  if (!value) return null
  return value + read.cgst_paise + read.sgst_paise + read.igst_paise + read.cess_paise + read.round_off_paise + (read.tcs_paise ?? 0) + (read.other_charges_paise ?? 0)
}

/** The checks a reading failed, less the one saying no value was found when its lines now give it. */
export const failedChecks = (reading: InvoiceReading) =>
  reading.checks.filter((c) => !c.ok && !(c.name === 'amounts_found' && reading.read?.total_paise && withValueFromLines(reading.read).added))

/** On a sale, a charge is booked as a line. Where the lines already have it, it is neither asked for again nor left out of the value. */
function withChargeInLines(read: Read): Read {
  const charge = read.other_charges_paise ?? 0
  const items = read.items ?? []
  const lines = items.reduce((sum, i) => sum + (i.amount_paise ?? 0), 0)
  if (!charge || !read.taxable_paise || items.some((i) => i.amount_paise == null) || lines !== read.taxable_paise + charge) return read
  return { ...read, taxable_paise: lines, other_charges_paise: 0, details: { ...read.details, freight_paise: '' } }
}

const factsOf = (read: Read, matched: InvoiceReading['suggested_party']): ReceiptFacts => ({
  seller: { name: read.supplier_name, gstin: read.supplier_gstin ?? '', original: String(read.details?.supplier_name_original ?? ''), address: read.supplier_address },
  buyer: { name: read.buyer_name, gstin: read.buyer_gstin ?? '', original: String(read.details?.buyer_name_original ?? ''), address: read.buyer_address },
  matched: matched ?? undefined,
  handwritten: (read.as_read as { head_printed?: unknown } | null | undefined)?.head_printed === false,
  kindReason: read.kind_reason ?? '',
  ownGstinGuess: read.own_gstin_guess ?? '',
  paymentMode: read.payment_mode,
  currency: read.currency,
  reverseCharge: read.details?.reverse_charge === 'yes',
  rejected: read.rejected ?? [],
})

/** Everything else the page prints, under the names a bill keeps it by. */
const detailsOf = (read: Read): Record<string, unknown> => ({
  ...read.details,
  supplier_name: normaliseName(read.supplier_name),
  supplier_gstin: read.supplier_gstin,
  supplier_pan: read.supplier_pan,
  supplier_address: read.supplier_address,
  buyer_name: normaliseName(read.buyer_name),
  buyer_gstin: read.buyer_gstin,
  buyer_address: read.buyer_address,
  place_of_supply: read.place_of_supply,
  payment_mode: read.payment_mode,
  payment_terms: read.payment_terms,
  currency: read.currency,
})

/** The reader adds freight into the other charges and says how much of them it was. */
function chargesOf(read: Read): Charges {
  const charges = read.other_charges_paise ?? 0
  const freight = Math.min(Number(read.details?.freight_paise ?? 0) || 0, charges)
  return { freight, other: charges - freight, tcs: read.tcs_paise, discount: read.discount_paise }
}

/** A voucher narration from what was read, the way a CA writes it: what, to or from whom, against which invoice. */
export function narrationFrom(read: Read, purchase: boolean, counterparty: string): string {
  const things = (read.items ?? [])
    .map((i) => normaliseName(i.description).slice(0, 40))
    .filter(Boolean)
    .slice(0, 3)
  const what = things.length ? things.join(', ') : (read.expense_hint || (purchase ? 'goods and services' : 'goods sold'))
  const who = counterparty ? `${purchase ? 'from' : 'to'} ${counterparty}` : ''
  const invoice = read.invoice_no ? `vide invoice ${read.invoice_no}` : ''
  return [`Being ${purchase ? 'purchase' : 'sale'} of ${what}`, who, invoice].filter(Boolean).join(' ').slice(0, 200)
}

/** The form for an uploaded invoice that is not booked yet. ``headLedger`` is the ledger its taxable value goes to. */
export function prefillFromReading(reading: InvoiceReading, headLedger?: string): VoucherPrefill | null {
  if (!reading.read) return null
  const { read: valued, added, fromTotal, oddRate } = withValueFromLines(reading.read)
  // The file's own kind, else what the names suggested; with neither, the person chooses (never a silent purchase).
  const decided = reading.kind === 'SALES' || reading.kind === 'PURCHASE' ? reading.kind : valued.suggested_kind
  const read = decided === 'SALES' ? withChargeInLines(valued) : valued
  const unsure = decided !== 'SALES' && decided !== 'PURCHASE'
  const purchase = decided !== 'SALES'
  const counterparty = unsure ? '' : purchase ? read.supplier_name : read.buyer_name
  return {
    kind: purchase ? 'PURCHASE' : 'SALES',
    kindUnsure: unsure,
    // The GSTIN printed on the client's side of the invoice: the buyer's on a purchase, the issuer's on a sale.
    ownGstin: (unsure ? read.own_gstin_guess : purchase ? read.buyer_gstin : read.supplier_gstin) || '',
    narration: unsure ? '' : narrationFrom(read, purchase, normaliseName(counterparty)),
    partyId: reading.suggested_party?.id,
    newParty: reading.suggested_party || !counterparty ? undefined : { name: normaliseName(counterparty), gstin: read.counterparty_gstin || (purchase ? read.supplier_gstin : read.buyer_gstin) || '' },
    reference: read.invoice_no,
    billDate: read.invoice_date,
    dueDate: read.due_date,
    taxablePaise: read.taxable_paise,
    cgstPaise: read.cgst_paise,
    sgstPaise: read.sgst_paise,
    igstPaise: read.igst_paise,
    cessPaise: read.cess_paise,
    roundOffPaise: read.round_off_paise,
    charges: chargesOf(read),
    printedTotal: read.total_paise,
    document: reading.document,
    headLedger,
    items: read.items ?? [],
    details: detailsOf(read),
    facts: { ...factsOf(read, reading.suggested_party), valueFrom: added ? (fromTotal ? 'total' : 'lines') : undefined, oddRate: reading.checks.some((c) => c.name === 'gst_amount' && !c.ok) ? undefined : oddRate },
  }
}

/**
 * The ledgers a bill's value before GST was posted to. One ledger is the usual case. A bill posted item by item is on a ledger per
 * product: it starts from the general ledger again, and saving puts each line back on its own. Anything else split is kept as it was split.
 */
function headsOf(bill: BillDetail, side: 'DR' | 'CR', general?: string): Pick<VoucherPrefill, 'headLedger' | 'heads' | 'itemwise'> {
  const open = bill.lines.filter((l) => !l.party && l.direction === side)
  const makesIt = (lines: typeof open) => lines.length > 0 && lines.reduce((sum, l) => sum + l.amount_paise, 0) === bill.taxable_paise
  const products = open.filter((l) => /^(Purchases|Sales) - /.test(l.ledger_name))
  if (bill.items?.length && makesIt(products)) return { headLedger: general ?? products[0]!.ledger_account, itemwise: true }
  const whole = open.find((l) => l.amount_paise === bill.taxable_paise)
  if (whole) return { headLedger: whole.ledger_account, itemwise: false }
  const split = open.filter((l) => l.ledger_group !== 'DUTIES_TAXES' && !NOT_A_HEAD.has(l.ledger_group))
  return makesIt(split) ? { heads: split.map((l) => ({ ledger: l.ledger_account, paise: l.amount_paise })), itemwise: false } : { itemwise: false }
}

/** A booked bill as a form to change: its figures, its own lines and details, and the ledger its taxable value went to. */
export function prefillOfBill(bill: BillDetail, document: string | undefined, reading?: InvoiceReading, general?: string): VoucherPrefill {
  const kind = bill.kind as VoucherPrefill['kind']
  // What was bought, or sold goods coming back (a credit note), is debited; the other two are credited.
  const side = kind === 'PURCHASE' || kind === 'CREDIT_NOTE' ? 'DR' : 'CR'
  const read = reading?.read
  const kept = (bill.details ?? {}) as Record<string, unknown>
  const paise = (key: string) => (typeof kept[key] === 'number' ? (kept[key] as number) : 0)
  // A purchase's tax collected at source is its own ledger; freight and loading are whatever else makes up the total (taxable value, tax,
  // round off, TCS, other charges, less TDS), so a bill booked with them is not changed into one without them.
  const tcs = kind === 'PURCHASE' ? bill.lines.filter((l) => l.ledger_name === 'TCS Receivable' && l.direction === 'DR').reduce((sum, l) => sum + l.amount_paise, 0) : 0
  const tax = bill.cgst_paise + bill.sgst_paise + bill.igst_paise + bill.cess_paise
  const rest = kind === 'PURCHASE' ? Math.max(0, bill.total_paise - bill.taxable_paise - (bill.rcm ? 0 : tax) - bill.round_off_paise + bill.tds_paise - tcs) : 0
  // How the bill splits them, when that was kept and still fits the amount booked.
  const named = { freight: paise('freight_paise'), hamali: paise('hamali_paise'), insurance: paise('insurance_paise') }
  const split = named.freight + named.hamali + named.insurance
  const own = kept[isPurchaseSide(kind) ? 'buyer_gstin' : 'supplier_gstin']
  return {
    kind,
    partyId: bill.party,
    ownGstin: typeof own === 'string' ? own : '',
    narration: bill.narration,
    reference: bill.reference,
    billDate: bill.bill_date,
    dueDate: bill.due_date,
    taxablePaise: bill.taxable_paise,
    cgstPaise: bill.cgst_paise,
    sgstPaise: bill.sgst_paise,
    igstPaise: bill.igst_paise,
    cessPaise: bill.cess_paise,
    roundOffPaise: bill.round_off_paise,
    charges: { ...(split <= rest ? { ...named, other: rest - split } : { other: rest }), tcs, tds: bill.tds_paise, discount: paise('discount_paise') },
    tdsSection: bill.lines.find((l) => l.tds_section)?.tds_section ?? '',
    rcm: bill.rcm,
    printedTotal: read?.total_paise,
    document,
    reviseBill: bill.id,
    ...headsOf(bill, side, general),
    items: bill.items?.length ? bill.items.map((line) => ({ ...blankLine(), ...line })) : (read?.items ?? []),
    details: Object.keys(kept).length || !read ? kept : detailsOf(read),
    facts: read ? factsOf(read, null) : undefined,
  }
}

/** A blank form for a bill keyed in by hand. */
export function blankPrefill(kind: VoucherPrefill['kind'], headLedger?: string): VoucherPrefill {
  return { kind, reference: '', cgstPaise: 0, sgstPaise: 0, igstPaise: 0, cessPaise: 0, roundOffPaise: 0, headLedger }
}
