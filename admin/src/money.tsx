import type { InvoiceRow, PaymentRow } from './api'
import type { Column } from './table'
import { Tag } from './ui'
import { day, dollars, rupees, type Tone } from './words'

export const STATES: Record<InvoiceRow['state'], [string, Tone]> = {
  due: ['Due', 'warn'],
  overdue: ['Overdue', 'bad'],
  paid: ['Paid', 'good'],
  credited: ['Credited', 'plain'],
  refund_due: ['Refund due', 'bad'],
  credit: ['Credit note', 'plain'],
}
export const MODES = [
  ['bank', 'Bank transfer'],
  ['upi', 'UPI'],
  ['cheque', 'Cheque'],
  ['cash', 'Cash'],
  ['card', 'Card'],
] as const
export const modeName = (mode: string) => MODES.find(([key]) => key === mode)?.[1] ?? mode
export const monthName = (first: string | null) => (first ? new Date(`${first}T00:00:00`).toLocaleDateString('en-IN', { month: 'long', year: 'numeric' }) : 'One-off')
export const State = ({ of }: { of: InvoiceRow['state'] }) => <Tag tone={STATES[of][1]}>{STATES[of][0]}</Tag>

/** Rupees in a column that adds up at the foot, with the dollars under them where the cost has them. */
export const money = <T,>(key: string, label: string, pick: (r: T) => number | null, cents?: (r: T) => number): Column<T> => ({
  key,
  label,
  kind: 'number',
  unit: '₹',
  value: (r) => {
    const paise = pick(r)
    return paise === null ? null : paise / 100
  },
  cell: (r) => {
    const paise = pick(r)
    return paise === null ? '—' : cents ? <>{rupees(paise)}<div className="cell-sub">{dollars(cents(r))}</div></> : rupees(paise)
  },
  total: (rows) => {
    const sum = rupees(rows.reduce((n, r) => n + (pick(r) ?? 0), 0))
    return cents ? <>{sum}<div className="cell-sub">{dollars(rows.reduce((n, r) => n + cents(r), 0))}</div></> : sum
  },
})

/** A credit note takes away from what was invoiced, so it counts as a minus in the column. */
const signed = (r: InvoiceRow, paise: number) => (r.kind === 'credit' ? -paise : paise)

export const invoiceColumns = (open: (id: string) => void, openFirm?: (id: string) => void): Column<InvoiceRow>[] => [
  { key: 'number', label: 'Number', value: (r) => r.number, cell: (r) => <button className="link date" onClick={() => open(r.id)}>{r.number}</button> },
  ...(openFirm ? [{ key: 'firm', label: 'Firm', value: (r: InvoiceRow) => r.firm_name, cell: (r: InvoiceRow) => <button className="link" onClick={() => openFirm(r.firm_id)}>{r.firm_name}</button> }] : []),
  { key: 'month', label: 'For', value: (r) => r.month, cell: (r) => <span className="date">{r.against ? `For ${r.against}` : monthName(r.month).replace(/^(\w{3})\w* (\d)/, '$1 $2')}</span> },
  { key: 'issued', label: 'Issued', value: (r) => r.issued_on, cell: (r) => <span className="date">{day(r.issued_on)}</span> },
  { key: 'due', label: 'Due', value: (r) => r.due_on, cell: (r) => <span className="date">{day(r.due_on)}</span> },
  money('total', 'Total', (r) => signed(r, r.total_paise)),
  money('paid', 'Received', (r) => r.paid_paise),
  money('tds', 'TDS', (r) => r.tds_paise),
  money('left', 'Outstanding', (r) => r.left_paise),
  { key: 'state', label: 'State', value: (r) => STATES[r.state][0], cell: (r) => <State of={r.state} /> },
]

export const paymentColumns = (withFirm: boolean): Column<PaymentRow>[] => [
  { key: 'on', label: 'Received', value: (p) => p.received_on, cell: (p) => <span className="date">{day(p.received_on)}</span> },
  ...(withFirm ? [{ key: 'firm', label: 'Firm', value: (p: PaymentRow) => p.firm_name, cell: (p: PaymentRow) => p.firm_name }] : []),
  { key: 'invoice', label: 'Invoice', value: (p) => p.invoice, cell: (p) => <span className="date">{p.invoice}</span> },
  { key: 'mode', label: 'How', value: (p) => modeName(p.mode), cell: (p) => <span className="date">{modeName(p.mode)}</span> },
  { key: 'reference', label: 'Reference', value: (p) => p.reference, cell: (p) => p.reference || '—' },
  { key: 'state', label: 'State', value: (p) => (p.reversal ? 'Reversal' : p.reversed ? 'Reversed' : 'Received'), cell: (p) => <Tag tone={p.reversal || p.reversed ? 'plain' : 'good'}>{p.reversal ? 'Reversal' : p.reversed ? 'Reversed' : 'Received'}</Tag> },
  money('tds', 'TDS', (p) => p.tds_paise),
  money('amount', 'Amount', (p) => p.amount_paise),
]
