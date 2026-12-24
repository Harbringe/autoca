import { useState } from 'react'
import { get } from './api'
import { categoryColumns, CostTrend, IncomeTrend, lineColumns, WhereItWent, type Amounts, type Category, type Line, type MonthCost } from './costing'
import { money } from './money'
import { DataTable } from './table'
import { Figures, Problem, Section, useLoad } from './ui'
import { MonthPicker, thisMonth } from './usage'
import { dollars, rupees } from './words'

interface Costs {
  total: Amounts
  invoiced_paise: number
  clients: (Amounts & { client_id: string; name: string })[]
  lines: Line[]
  trend: MonthCost[]
  categories: Category[]
}

/** What one firm costs, down to its clients and to the lines of the bills it has a share in. */
export function FirmCosts({ id, name }: { id: string; name: string }) {
  const [month, setMonth] = useState(thisMonth)
  const { data, error } = useLoad(() => get<Costs>(`/admin-api/firms/${id}/costs?month=${month}`), `firm-costs${id}:${month}`)
  const used = data?.categories.filter((c) => data.total.by[c.key]) ?? []
  return (
    <>
      <div className="row"><MonthPicker month={month} onChange={setMonth} /></div>
      <Problem message={error} />
      {data && (
        <>
          <Figures
            items={[
              ['Cost', rupees(data.total.gross_paise), `${dollars(data.total.gross_cents)}, its share of every bill`],
              ['Covered by credits', rupees(data.total.credit_paise), dollars(data.total.credit_cents)],
              ['Invoiced', rupees(data.invoiced_paise), 'for the month, before tax'],
              ['Invoiced less cost', rupees(data.invoiced_paise - data.total.gross_paise)],
            ]}
          />
          <div className="halves">
            <WhereItWent total={data.total} categories={data.categories} />
            <IncomeTrend trend={data.trend} />
          </div>
          <CostTrend trend={data.trend} categories={data.categories} />
          <Section title="By client">
            <DataTable name={`${name} cost by client ${month}`} rows={data.clients} rowKey={(c) => c.client_id} start={{ key: 'gross', down: true }} empty="Nothing was spent on this firm’s clients this month."
              columns={[{ key: 'name', label: 'Client', value: (c) => c.name, cell: (c) => c.name }, ...categoryColumns<Costs['clients'][number]>(used), money<Costs['clients'][number]>('gross', 'Cost', (c) => c.gross_paise, (c) => c.gross_cents)]} />
          </Section>
          <Section title="Its share of each bill">
            <DataTable name={`${name} share of bills ${month}`} rows={data.lines} rowKey={(r) => r.id} start={{ key: 'share', down: true }} empty="It has no share in any bill this month."
              columns={[...lineColumns(data.categories).map((c) => (c.key === 'gross' ? { ...c, label: 'Whole bill' } : c)), { key: 'split', label: 'Divided by', value: (r) => r.split, cell: (r) => r.split }, money<Line>('share', 'Its share', (r) => r.share_paise)]} />
          </Section>
        </>
      )}
      {!data && !error && <p className="muted">Adding it up…</p>}
    </>
  )
}
