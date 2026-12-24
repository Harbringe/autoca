import { useState } from 'react'
import { get, type Business, type InvoiceRow, type PaymentRow, type Plan } from './api'
import { invoiceColumns, money, paymentColumns } from './money'
import { DataTable, type Column } from './table'
import { Figures, Page, Problem, Tabs, useLoad } from './ui'
import { count, MonthPicker, thisMonth } from './usage'
import { day, rupees } from './words'

export interface FirmMonth {
  firm_id: string
  name: string
  plan: string | null
  billable_clients: number
  estimate_paise: number | null
  invoiced_paise: number | null
  cost_paise: number
  left_paise: number
}
interface Overview {
  since: string | null
  firms: FirmMonth[]
  invoices: InvoiceRow[]
  payments: PaymentRow[]
  plans: Plan[]
  business: Business
}

/** A firm nobody invoiced still cost something, so it counts here as a loss: the column has to agree with the two beside it. */
export const left = (f: Pick<FirmMonth, 'invoiced_paise' | 'cost_paise'>) => (f.invoiced_paise ?? 0) - f.cost_paise

export function Billing({ openFirm, openInvoice }: { openFirm: (id: string) => void; openInvoice: (id: string) => void }) {
  const [month, setMonth] = useState(thisMonth)
  const [tab, setTab] = useState<'month' | 'invoices' | 'payments'>('month')
  const { data, error } = useLoad(() => get<Overview>(`/admin-api/billing?month=${month}`), `billing${month}`)
  const firms = data?.firms ?? []
  const sum = (pick: (f: FirmMonth) => number | null) => firms.reduce((n, f) => n + (pick(f) ?? 0), 0)
  // Before counting began there is nothing to charge from, which is not the same as nothing used.
  const uncounted = !!data && (!data.since || month < data.since.slice(0, 7))
  const overdue = (data?.invoices ?? []).filter((i) => i.state === 'overdue')

  const columns: Column<FirmMonth>[] = [
    { key: 'name', label: 'Firm', value: (f) => f.name, cell: (f) => <button className="link" onClick={() => openFirm(f.firm_id)}>{f.name}</button> },
    { key: 'plan', label: 'Plan', value: (f) => f.plan, cell: (f) => (f.plan ? <span className="date">{f.plan}</span> : <span className="muted">No plan</span>) },
    { key: 'clients', label: 'Billable clients', kind: 'number', value: (f) => (uncounted ? null : f.billable_clients), cell: (f) => (uncounted ? '—' : count(f.billable_clients)), total: () => (uncounted ? '—' : count(sum((f) => f.billable_clients))) },
    { ...money<FirmMonth>('estimate', 'Comes to', (f) => (uncounted ? null : f.estimate_paise)), hint: 'Before tax, from the plan and the work done in the month' },
    { ...money<FirmMonth>('invoiced', 'Invoiced', (f) => f.invoiced_paise), hint: 'Before tax, less credits' },
    { ...money<FirmMonth>('cost', 'Cost', (f) => f.cost_paise), hint: 'The firm’s share of every bill, before credits' },
    { ...money<FirmMonth>('margin', 'Invoiced less cost', left), hint: 'Before tax' },
    { ...money<FirmMonth>('left', 'Outstanding now', (f) => f.left_paise), hint: 'All months, including tax' },
  ]

  return (
    <Page title="Billing" about="Invoices are made on a firm’s Billing tab, after a preview. Nothing is sent or charged by itself." side={<MonthPicker month={month} onChange={setMonth} />}>
      <Problem message={error} />
      {data && !data.business.legal_name && <p className="told">Fill in your business details under Settings before issuing the first invoice.</p>}
      {data && !data.plans.length && <p className="told">There are no plans yet. Create one under Plans, then put each firm on it.</p>}
      {uncounted && <p className="told">{data.since ? `Usage was counted from ${day(data.since)}, so this month cannot be worked out.` : 'Usage has not been counted yet.'}</p>}
      {data && (
        <Figures
          items={[
            ['Month comes to', uncounted ? '—' : rupees(sum((f) => f.estimate_paise)), 'before tax'],
            ['Invoiced for the month', rupees(sum((f) => f.invoiced_paise)), 'before tax'],
            ['Outstanding now', rupees(sum((f) => f.left_paise)), 'all months'],
            ['Overdue', rupees(overdue.reduce((n, i) => n + i.left_paise, 0)), `${count(overdue.length)} ${overdue.length === 1 ? 'invoice' : 'invoices'}`],
          ]}
        />
      )}
      <Tabs tabs={[['month', 'By firm'], ['invoices', 'Invoices'], ['payments', 'Payments']] as const} at={tab} go={setTab} />
      {tab === 'month' && <DataTable name={`Billing ${month}`} search="Search firms" columns={columns} rows={data?.firms ?? null} rowKey={(f) => f.firm_id} note="Cost is each firm’s share of the bills. What could not be divided is under Costs." />}
      {tab === 'invoices' && <DataTable name="Invoices" search="Search invoices" columns={invoiceColumns(openInvoice, openFirm)} rows={data?.invoices ?? null} rowKey={(i) => i.id} empty="No invoices yet. Open a firm’s Billing tab to make one." />}
      {tab === 'payments' && <DataTable name="Payments" search="Search payments" columns={paymentColumns(true)} rows={data?.payments ?? null} rowKey={(p) => p.id} empty="No payments yet. Open an invoice to record one." />}
    </Page>
  )
}
