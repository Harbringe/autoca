// Costs as the server gives them, and the views of them shared by Home, Costs and a firm's page.

import { useState } from 'react'
import { Columns, Split, type Group, type Part } from './charts'
import { money, monthName } from './money'
import { DataTable, type Column } from './table'
import { Panel, Tag } from './ui'

export interface Amounts {
  gross_paise: number
  credit_paise: number
  net_paise: number
  by: Record<string, number>
}
export type MonthCost = Amounts & { month: string; invoiced_paise: number }
export interface Category {
  key: string
  name: string
}
export interface Line {
  id: string
  vendor: string
  service: string
  category: string
  kind: 'billed' | 'running' | 'estimated'
  original: string
  /** Rupees to the dollar, when that is a guess. */
  rate: string
  gross_paise: number
  credit_paise: number
  net_paise: number
  split: string
  unsplit_paise: number
  why: string
  reference: string
  share_paise: number | null
}
export interface Overview {
  month: string
  total: Amounts
  unsplit: Amounts
  invoiced_paise: number
  firms: (Amounts & { firm_id: string; name: string; invoiced_paise: number })[]
  lines: Line[]
  trend: MonthCost[]
  ai: {
    work: { purpose: string; model: string; calls: number; failed: number; unpriced: number; tokens_in: number; tokens_out: number; cost_paise: number }[]
    days: { day: string; cost_paise: number }[]
    billed_paise: number | null
    recorded_paise: number | null
  }
  rate: string
  since: string | null
  open: boolean
  aws: 'billed' | 'running' | 'none'
  aws_taken_at: string | null
  categories: Category[]
}

export const partsOf = (by: Record<string, number>, categories: Category[]): Part[] => categories.map((c) => ({ key: c.key, name: c.name, color: `var(--${c.key})`, paise: by[c.key] ?? 0 }))

const monthOf = (m: string) => monthName(`${m}-01`)
const group = (m: MonthCost, parts: Part[]): Group => ({ key: m.month, short: new Date(`${m.month}-01T00:00:00`).toLocaleDateString('en-IN', { month: 'short' }), long: monthOf(m.month), parts })

/** A chart of months that turns into the table of the same figures. */
function Months({ title, name, trend, groups, side, columns, empty }: { title: string; name: string; trend: MonthCost[]; groups: Group[]; side?: boolean; columns: Column<MonthCost>[]; empty: string }) {
  const [table, setTable] = useState(false)
  return (
    <Panel title={title} side={<button className="quiet" onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show table'}</button>}>
      {table ? <DataTable name={name} rows={trend} rowKey={(m) => m.month} start={{ key: 'month', down: true }} columns={[{ key: 'month', label: 'Month', value: (m) => m.month, cell: (m) => <span className="date">{monthOf(m.month)}</span> }, ...columns]} /> : <Columns name={title} groups={groups} side={side} empty={empty} />}
    </Panel>
  )
}

export const CostTrend = ({ trend, categories }: { trend: MonthCost[]; categories: Category[] }) => (
  <Months title="Cost each month" name="Cost by month" trend={trend} groups={trend.map((m) => group(m, partsOf(m.by, categories)))} empty="No costs in these twelve months."
    columns={[...categoryColumns<MonthCost>(categories), money('gross', 'Cost', (m) => m.gross_paise), money('credit', 'Credits', (m) => m.credit_paise), money('net', 'You pay', (m) => m.net_paise)]} />
)

export const IncomeTrend = ({ trend }: { trend: MonthCost[] }) => (
  <Months title="Invoiced against cost" name="Income and cost by month" trend={trend} side empty="Nothing invoiced and nothing spent in these twelve months."
    groups={trend.map((m) => group(m, [{ key: 'in', name: 'Invoiced, before tax', color: 'var(--brand)', paise: m.invoiced_paise }, { key: 'out', name: 'Cost, before credits', color: 'var(--muted)', paise: m.gross_paise }]))}
    columns={[money('in', 'Invoiced', (m) => m.invoiced_paise), money('out', 'Cost', (m) => m.gross_paise), money('left', 'Invoiced less cost', (m) => m.invoiced_paise - m.gross_paise)]} />
)

export const WhereItWent = ({ total, categories, title = 'Where the money went' }: { total: Amounts; categories: Category[]; title?: string }) => (
  <Panel title={title}>
    <Split parts={partsOf(total.by, categories)} empty="No costs recorded for this month yet." />
  </Panel>
)

export const categoryColumns = <T extends Amounts>(categories: Category[]): Column<T>[] => categories.map((c) => money<T>(c.key, c.name, (r) => r.by[c.key] ?? 0))

const KINDS = { billed: ['Billed', 'good'], running: ['So far', 'info'], estimated: ['Estimated', 'warn'] } as const
export const KindTag = ({ kind }: { kind: Line['kind'] }) => <Tag tone={KINDS[kind][1]}>{KINDS[kind][0]}</Tag>
export const kindName = (kind: Line['kind']) => KINDS[kind][0]

export const Guess = ({ rate }: { rate: string }) => (rate ? <div className="cell-sub">at ₹{Number(rate)}, a guess</div> : null)

export const lineColumns = (categories: Category[]): Column<Line>[] => {
  const name = (key: string) => categories.find((c) => c.key === key)?.name ?? key
  return [
    { key: 'what', label: 'What', value: (r) => `${r.vendor} ${r.service}`.trim(), cell: (r) => <>{r.service || r.vendor}<div className="cell-sub">{r.service ? r.vendor : ''}</div></> },
    { key: 'category', label: 'Type', value: (r) => name(r.category), cell: (r) => <span className="date">{name(r.category)}</span> },
    { key: 'kind', label: 'Basis', value: (r) => kindName(r.kind), cell: (r) => <KindTag kind={r.kind} /> },
    { key: 'original', label: 'On the bill', kind: 'number', cell: (r) => <>{r.original}<Guess rate={r.rate} /></> },
    money('gross', 'Cost', (r) => r.gross_paise),
  ]
}
