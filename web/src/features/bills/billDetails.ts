// The other things a bill prints, as fields a person can read, correct and add: grouped into pages, with only the filled ones showing.

import { formatDate, parseDate } from '@/lib/format'

export interface DetailField {
  key: string
  label: string
  kind?: 'date' | 'choice'
  choices?: [string, string][]
  max: number
}

const PAID_BY: [string, string][] = [
  ['cash', 'Cash'], ['card', 'Card'], ['upi', 'UPI'], ['bank_transfer', 'Bank transfer'], ['cheque', 'Cheque'], ['credit', 'On credit (not yet paid)'],
]
const DOCUMENT_TYPES: [string, string][] = [
  ['tax_invoice', 'Tax invoice'], ['bill_of_supply', 'Bill of supply'], ['credit_note', 'Credit note'], ['debit_note', 'Debit note'], ['receipt', 'Receipt'],
  ['proforma', 'Proforma'], ['delivery_challan', 'Delivery challan'], ['other', 'Other'],
]

const side = (who: 'supplier' | 'buyer'): DetailField[] => [
  { key: `${who}_name`, label: 'Name on the bill', max: 200 },
  { key: `${who}_name_original`, label: 'Name as written', max: 200 },
  { key: `${who}_gstin`, label: 'GSTIN', max: 15 },
  { key: `${who}_pan`, label: 'PAN', max: 10 },
  { key: `${who}_address`, label: 'Address', max: 500 },
  { key: `${who}_state_code`, label: 'State code', max: 2 },
  { key: `${who}_fssai`, label: 'FSSAI', max: 20 },
  ...(who === 'supplier' ? [{ key: 'supplier_phone', label: 'Phone', max: 60 }, { key: 'supplier_email', label: 'Email', max: 120 }] : []),
]

export interface DetailGroup {
  name: string
  fields: DetailField[]
}

/** The pages, in order. The party's own side comes first; what the bill prints of this client comes last. */
export function detailGroups(purchaseSide: boolean): DetailGroup[] {
  return [
    {
      name: 'Party',
      fields: [
        ...side(purchaseSide ? 'supplier' : 'buyer'),
        { key: 'contact_person', label: 'Contact person', max: 120 },
        { key: 'place_of_supply', label: 'Place of supply', max: 80 },
        { key: 'ship_to_name', label: 'Ship to', max: 200 },
        { key: 'ship_to_address', label: 'Ship-to address', max: 500 },
      ],
    },
    {
      name: 'Transport',
      fields: [
        { key: 'vehicle_no', label: 'Vehicle no.', max: 40 },
        { key: 'eway_bill_no', label: 'E-way bill', max: 40 },
        { key: 'transport_name', label: 'Transporter', max: 120 },
        { key: 'transport_mode', label: 'Transport mode', max: 40 },
        { key: 'lr_no', label: 'LR no.', max: 60 },
        { key: 'do_no', label: 'DO no.', max: 60 },
        { key: 'broker', label: 'Broker', max: 120 },
      ],
    },
    {
      name: 'Order and e-invoice',
      fields: [
        { key: 'po_number', label: 'PO no.', max: 60 },
        { key: 'po_date', label: 'PO date', kind: 'date', max: 20 },
        { key: 'irn', label: 'IRN', max: 80 },
        { key: 'ack_no', label: 'Ack no.', max: 40 },
        { key: 'ack_date', label: 'Ack date', kind: 'date', max: 20 },
        { key: 'document_type', label: 'Document type', kind: 'choice', choices: DOCUMENT_TYPES, max: 40 },
      ],
    },
    {
      name: 'Payment',
      fields: [
        { key: 'due_date', label: 'Due date', kind: 'date', max: 10 },
        { key: 'payment_terms', label: 'Payment terms', max: 200 },
        { key: 'payment_mode', label: 'Paid by', kind: 'choice', choices: PAID_BY, max: 20 },
        { key: 'bank_name', label: 'Seller’s bank', max: 120 },
        { key: 'bank_account_no', label: 'Account no.', max: 40 },
        { key: 'bank_ifsc', label: 'IFSC', max: 11 },
        { key: 'currency', label: 'Currency', max: 8 },
        { key: 'amount_in_words', label: 'Amount in words', max: 300 },
        { key: 'notes', label: 'Notes', max: 500 },
      ],
    },
    { name: 'This client, as printed', fields: side(purchaseSide ? 'buyer' : 'supplier') },
  ]
}

const ALL = [...new Map(detailGroups(true).flatMap((g) => g.fields).map((f) => [f.key, f])).values()]

/** Nothing a person acts on: rupees is the only currency booked, "other" says the type is not known. */
const SAYS_NOTHING: Record<string, string> = { currency: 'INR', document_type: 'other' }

/** What was read or kept, as the boxes show it: dates the Indian way round, and only the fields this panel has. */
export function detailsToShow(read: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const field of ALL) {
    const value = read[field.key]
    if (typeof value !== 'string' || !value || SAYS_NOTHING[field.key] === value) continue
    out[field.key] = field.kind === 'date' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDate(value) : value
  }
  return out
}

/** The same the other way, for sending. The due date is a field of the bill itself and goes on its own. */
export function detailsToSend(shown: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const field of ALL) {
    const value = (shown[field.key] ?? '').trim()
    if (!value || field.key === 'due_date') continue
    out[field.key] = (field.kind === 'date' ? (parseDate(value) ?? value) : value).slice(0, field.max)
  }
  return out
}
