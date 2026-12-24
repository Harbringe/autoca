import { useState } from 'react'
import { get, post, type InvoiceRow, type PaymentRow, type Plan, type Subscription } from './api'
import { invoiceColumns, money, paymentColumns } from './money'
import { DataTable } from './table'
import { Facts, Form, Panel, Problem, Section, useLoad, useRun } from './ui'
import { day, rupees } from './words'

interface Data {
  subscription: Subscription | null
  plans: Plan[]
  invoices: InvoiceRow[]
  payments: PaymentRow[]
}
export interface Line {
  text: string
  amount_paise: number
}
interface Draft {
  month: string | null
  lines: Line[]
  clients: string[]
  taxable_paise: number
  cgst_paise: number
  sgst_paise: number
  igst_paise: number
  total_paise: number
  warnings: string[]
  problem: string
}
const planName = (p: Plan) => `${p.name}, version ${p.version}`
const lastMonth = () => {
  const d = new Date()
  d.setDate(0)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

export function FirmBilling({ id, name, go }: { id: string; name: string; go: (path: string) => void }) {
  const { data, error, again } = useLoad(() => get<Data>(`/admin-api/firms/${id}/billing`), `firm-billing${id}`)
  const { problem, run } = useRun(again)
  const [editing, setEditing] = useState(false)
  const [asked, setAsked] = useState<Record<string, string> | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  if (!data) return <Problem message={error} />
  const { subscription: s, plans } = data
  const terms = (p: Plan) => `${rupees(p.per_client_paise)} a billable client${p.minimum_paise ? `, at least ${rupees(p.minimum_paise)} a month` : ''}${p.included_clients ? `, first ${p.included_clients} included` : ''}`

  return (
    <>
      <Problem message={problem || error} />
      {editing ? (
        <Form
          title={`Plan and billing details for ${name}`}
          reason
          submit="Save"
          onCancel={() => setEditing(false)}
          fields={[
            { name: 'plan_id', label: 'Plan', value: s?.plan.id, options: plans.map((p) => [p.id, `${planName(p)}: ${terms(p)}`] as const), wide: true, required: true },
            { name: 'discount_percent', label: 'Discount, %', type: 'number', value: s?.discount_percent || '' },
            { name: 'discount_until', label: 'Discount’s last day', type: 'date', value: s?.discount_until },
            { name: 'legal_name', label: 'Legal name (empty: the firm’s name)', value: s?.legal_name },
            { name: 'gstin', label: 'GSTIN', value: s?.gstin },
            { name: 'state_code', label: 'State code, if no GSTIN', value: s?.state_code },
            { name: 'email', label: 'Billing email', type: 'email', value: s?.email },
            { name: 'address', label: 'Billing address', type: 'area', value: s?.address },
          ]}
          onSubmit={async (v) => {
            if (await run(() => post(`/admin-api/firms/${id}/subscription`, v))) {
              setEditing(false)
              setDraft(null)
            }
          }}
        />
      ) : (
        <div className="halves">
          <Panel title="Plan and billing details" side={plans.length > 0 && <button onClick={() => setEditing(true)}>{s ? 'Edit' : 'Choose a plan'}</button>}>
            {s ? (
              <Facts
                rows={[
                  ['Plan', planName(s.plan)],
                  ['Price', terms(s.plan)],
                  ['Discount', s.discount_percent ? `${s.discount_percent}%${s.discount_until ? ` until ${day(s.discount_until)}` : ''}` : 'None'],
                  ['Legal name', s.legal_name || name],
                  ['GSTIN', s.gstin || 'Not given'],
                  ['Address', s.address || 'Not given'],
                  ['Billing email', s.email || 'Not given'],
                ]}
              />
            ) : (
              <p className="muted">{plans.length ? 'This firm is not on a plan, so nothing can be worked out for it yet.' : 'There are no plans yet. Create one under Plans first.'}</p>
            )}
          </Panel>
          <Panel title="Make an invoice">
            <Form
              submit="Preview"
              about="For a month’s work, a one-off charge, or both."
              fields={[
                { name: 'month', label: 'Month (empty: none)', type: 'month', value: lastMonth() },
                { name: 'extra', label: 'Extra line' },
                { name: 'extra_amount', label: 'Its amount, ₹', type: 'money' },
              ]}
              onSubmit={(v) =>
                run(async () => {
                  setDraft(null)
                  setDraft(await post<Draft>(`/admin-api/firms/${id}/invoice-preview`, v))
                  setAsked(v)
                })
              }
            />
          </Panel>
        </div>
      )}
      {draft && asked && (
        <section className="once" aria-label="Invoice preview">
          <h2>Preview, not issued yet</h2>
          <DataTable
            name="Invoice preview"
            download={false}
            rows={[
              ...draft.lines,
              ...(draft.cgst_paise ? [{ text: 'CGST 9%', amount_paise: draft.cgst_paise }, { text: 'SGST 9%', amount_paise: draft.sgst_paise }] : []),
              ...(draft.igst_paise ? [{ text: 'IGST 18%', amount_paise: draft.igst_paise }] : []),
            ]}
            rowKey={(l) => l.text}
            columns={[{ key: 'text', label: 'Charge', cell: (l) => l.text }, { ...money<Line>('amount', 'Amount', (l) => l.amount_paise), value: undefined }]}
          />
          {draft.clients.length > 0 && <p className="muted">Clients charged for: {draft.clients.join(', ')}.</p>}
          {draft.warnings.map((w) => (
            <p key={w} className="told">
              {w}
            </p>
          ))}
          <Problem message={draft.problem} />
          <div className="row">
            <button
              className="primary"
              disabled={!!draft.problem}
              onClick={() =>
                void run(async () => {
                  const made = await post<{ id: string }>(`/admin-api/firms/${id}/invoices`, { ...asked, total_paise: draft.total_paise })
                  go(`invoices/${made.id}`)
                })
              }
            >
              Issue invoice for {rupees(draft.total_paise)}
            </button>
            <button onClick={() => setDraft(null)}>Discard</button>
            <span className="muted">Once issued it cannot be edited, only credited.</span>
          </div>
        </section>
      )}
      <Section title="Invoices">
        <DataTable name={`${name} invoices`} columns={invoiceColumns((i) => go(`invoices/${i}`))} rows={data.invoices} rowKey={(i) => i.id} empty="No invoices yet." />
      </Section>
      <Section title="Payments">
        <DataTable name={`${name} payments`} columns={paymentColumns(false)} rows={data.payments} rowKey={(p) => p.id} empty="No payments yet. Open an invoice to record one." />
      </Section>
    </>
  )
}
