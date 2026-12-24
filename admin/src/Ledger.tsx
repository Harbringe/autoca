import { useState } from 'react'
import { get } from './api'
import { money } from './money'
import { DataTable } from './table'
import { Figures, Page, Problem, useLoad } from './ui'
import { day, rupees } from './words'

interface Entry {
  id: string
  on: string
  firm_name: string
  entry: string
  evidence: string
  billed_paise: number
  in_paise: number
  tds_paise: number
  out_paise: number
}
const NAMES: Record<string, string> = { invoice: 'Invoice', credit: 'Credit note', payment: 'Payment', reversal: 'Payment reversed', cost: 'Bill paid', ai_cost: 'AI, not billed yet' }
const years = () => {
  const now = new Date()
  const start = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1
  // The platform began in 2026, so there is no earlier year to show.
  return Array.from({ length: start - 2025 }, (_, i) => `${start - i}-${String((start - i + 1) % 100).padStart(2, '0')}`)
}

export function Ledger() {
  const [year, setYear] = useState(() => years()[0]!)
  const [kind, setKind] = useState('')
  const { data, error } = useLoad(() => get<{ rows: Entry[] }>(`/admin-api/ledger?year=${year}`), `ledger${year}`)
  const all = data?.rows ?? []
  const sum = (key: 'billed_paise' | 'in_paise' | 'tds_paise' | 'out_paise') => all.reduce((n, r) => n + r[key], 0)
  // A zero in a ledger column is an entry that does not belong there: leave the cell empty, as on paper.
  const column = (key: 'billed_paise' | 'in_paise' | 'tds_paise' | 'out_paise', label: string) => ({ ...money<Entry>(key, label, (r) => r[key]), cell: (r: Entry) => (r[key] ? rupees(r[key]) : '') })
  return (
    <Page
      title="Ledger"
      about="Money in and out for the financial year. A mistake is corrected by a new entry, never by an edit."
      side={
        <label className="inline">
          Year
          <select value={year} onChange={(e) => setYear(e.target.value)}>
            {years().map((y) => (
              <option key={y}>{y}</option>
            ))}
          </select>
        </label>
      }
    >
      <Problem message={error} />
      {data && (
        <Figures
          items={[
            ['Billed, less credits', rupees(sum('billed_paise')), 'including tax'],
            ['Received', rupees(sum('in_paise'))],
            ['TDS to claim', rupees(sum('tds_paise')), 'check against Form 26AS'],
            ['Costs', rupees(sum('out_paise')), 'bills after credits, and AI not billed yet'],
          ]}
        />
      )}
      <DataTable
        name={`Ledger ${year}`}
        search="Search the ledger"
        rows={data ? all.filter((r) => !kind || r.entry === kind) : null}
        rowKey={(r) => r.id}
        empty="No entries in this year."
        filters={
          <select aria-label="Kind of entry" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All entries</option>
            {Object.entries(NAMES).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        }
        columns={[
          { key: 'on', label: 'Date', value: (r) => r.on, cell: (r) => <span className="date">{day(r.on)}</span> },
          { key: 'firm', label: 'Firm', value: (r) => r.firm_name, cell: (r) => r.firm_name },
          { key: 'entry', label: 'Entry', value: (r) => NAMES[r.entry] ?? r.entry, cell: (r) => NAMES[r.entry] ?? r.entry },
          { key: 'evidence', label: 'Evidence', value: (r) => r.evidence, cell: (r) => <span className="muted">{r.evidence}</span> },
          column('billed_paise', 'Billed'),
          column('in_paise', 'Received'),
          column('tds_paise', 'TDS'),
          column('out_paise', 'Cost'),
        ]}
        note="Costs come from the bills under Costs. A bill that credits covered in full cost nothing, so it is not here."
      />
    </Page>
  )
}
