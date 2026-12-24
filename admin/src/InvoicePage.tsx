import { useState } from 'react'
import { get, post, type InvoiceRow, type PaymentRow } from './api'
import type { Line } from './FirmBilling'
import { modeName, money, MODES, monthName, State } from './money'
import { DataTable } from './table'
import { Form, Page, Problem, Section, Tag, useLoad, useRun } from './ui'
import { day, rupees } from './words'

interface Party {
  legal_name: string
  address: string
  gstin: string
  email: string
  sac?: string
  state_code?: string
}
type Full = InvoiceRow & { lines: Line[]; clients: string[]; seller: Party; buyer: Party; cgst_paise: number; sgst_paise: number; igst_paise: number; payments: PaymentRow[] }
const today = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const block = (p: Party) => [p.address, p.gstin && `GSTIN ${p.gstin}`, p.email].filter(Boolean).join('\n')
const plainRupees = (paise: number) => (paise / 100).toFixed(2)

export function InvoicePage({ id, go }: { id: string; go: (path: string) => void }) {
  const { data, error, again } = useLoad(() => get<Full>(`/admin-api/invoices/${id}`), `invoice${id}`)
  const { problem, run } = useRun(again)
  const [asking, setAsking] = useState<'pay' | 'credit' | string | null>(null)
  if (!data) return <Problem message={error} />
  const credit = data.kind === 'credit'
  const creditable = data.total_paise - data.credited_paise
  const send = async (work: () => Promise<unknown>) => {
    if (await run(work)) setAsking(null)
  }

  return (
    <Page
      title={
        <>
          {data.number} <State of={data.state} />
        </>
      }
      about={<button className="link no-print" onClick={() => go(`firms/${data.firm_id}/billing`)}>{data.firm_name}</button>}
      side={
        <>
          <button onClick={() => window.print()}>Print or save as PDF</button>
          {!credit && creditable > 0 && <button onClick={() => setAsking('credit')}>Credit note</button>}
          {!credit && data.left_paise > 0 && (
            <button className="primary" onClick={() => setAsking('pay')}>
              Record payment
            </button>
          )}
        </>
      }
    >
      <div className="no-print section">
        <Problem message={problem} />
        {asking === 'pay' && (
          <Form
            title={`Payment for ${data.number}`}
            about={`${rupees(data.left_paise)} is outstanding.`}
            submit="Record payment"
            onCancel={() => setAsking(null)}
            fields={[
              { name: 'amount', label: 'Received, ₹', type: 'money', value: plainRupees(data.left_paise), required: true },
              { name: 'tds', label: 'TDS they deducted, ₹', type: 'money' },
              { name: 'received_on', label: 'Received on', type: 'date', value: today(), max: today(), required: true },
              { name: 'mode', label: 'How', options: MODES },
              { name: 'reference', label: 'Reference, such as the UTR' },
            ]}
            onSubmit={(v) => send(() => post(`/admin-api/invoices/${id}/payments`, v))}
          />
        )}
        {asking === 'credit' && (
          <Form title={`Credit note against ${data.number}`} about="Takes back part or all of what was charged, tax included." reason submit="Issue credit note" onCancel={() => setAsking(null)} fields={[{ name: 'amount', label: 'Amount including tax, ₹', type: 'money', value: plainRupees(creditable), required: true }]} onSubmit={(v) => send(() => post(`/admin-api/invoices/${id}/credit`, v))} />
        )}
      </div>
      <article className="paper">
        <div className="head-row">
          <div>
            <h2>{data.seller.legal_name}</h2>
            <address>{block(data.seller)}</address>
          </div>
          <div style={{ textAlign: 'right' }}>
            <h2>{credit ? 'Credit note' : data.seller.gstin ? 'Tax invoice' : 'Invoice'}</h2>
            <div>{data.number}</div>
            <div className="muted">Issued {day(data.issued_on)}</div>
            {data.due_on && <div className="muted">Due {day(data.due_on)}</div>}
            {data.against && <div className="muted">Against {data.against}</div>}
          </div>
        </div>
        <div>
          <span className="muted small">Billed to</span>
          <h2>{data.buyer.legal_name}</h2>
          <address>{block(data.buyer)}</address>
        </div>
        <DataTable
          name="Charges"
          download={false}
          rows={data.lines}
          rowKey={(l) => l.text}
          columns={[
            { key: 'text', label: `For ${data.month ? monthName(data.month) : 'services'}${data.seller.sac ? ` (SAC ${data.seller.sac})` : ''}`, cell: (l) => l.text },
            { ...money<Line>('amount', 'Amount', (l) => l.amount_paise), value: undefined, total: undefined },
          ]}
        />
        <dl className="facts sums">
          <dt>Before tax</dt>
          <dd>{rupees(data.taxable_paise)}</dd>
          {data.cgst_paise > 0 && [<dt key="c">CGST 9%</dt>, <dd key="cv">{rupees(data.cgst_paise)}</dd>, <dt key="s">SGST 9%</dt>, <dd key="sv">{rupees(data.sgst_paise)}</dd>]}
          {data.igst_paise > 0 && [<dt key="i">IGST 18%</dt>, <dd key="iv">{rupees(data.igst_paise)}</dd>]}
          {!data.tax_paise && [<dt key="n">GST</dt>, <dd key="nv">Not charged</dd>]}
          <dt className="last">Total</dt>
          <dd className="last">{rupees(data.total_paise)}</dd>
        </dl>
        {data.clients.length > 0 && !credit && <p className="muted small">Clients charged for: {data.clients.join(', ')}.</p>}
      </article>
      {!credit && (
        <div className="no-print">
          <Section title="Payments">
            <DataTable
              name={`${data.number} payments`}
              download={false}
              rows={data.payments}
              rowKey={(p) => p.id}
              empty="Nothing received yet."
              under={(p) => (asking === p.id ? <Form title="Reverse this payment" about="Adds an opposite entry, so both stay on record." reason danger submit="Reverse payment" onCancel={() => setAsking(null)} onSubmit={(v) => send(() => post(`/admin-api/payments/${p.id}/reverse`, v))} /> : null)}
              columns={[
                { key: 'on', label: 'Received', value: (p) => p.received_on, cell: (p) => <span className="date">{day(p.received_on)}</span> },
                { key: 'mode', label: 'How', cell: (p) => modeName(p.mode) },
                { key: 'reference', label: 'Reference', cell: (p) => p.reference || '—' },
                money<PaymentRow>('tds', 'TDS', (p) => p.tds_paise),
                money<PaymentRow>('amount', 'Amount', (p) => p.amount_paise),
                { key: 'do', label: '', kind: 'action', cell: (p) => (p.reversal ? <Tag>Reversal</Tag> : p.reversed ? <Tag>Reversed</Tag> : <button onClick={() => setAsking(p.id)}>Reverse</button>) },
              ]}
            />
          </Section>
        </div>
      )}
    </Page>
  )
}
