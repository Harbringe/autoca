import { useState } from 'react'
import { get } from './api'
import { DataTable, type Column } from './table'
import { Figures, Page, Panel, Problem, Section, useLoad } from './ui'
import { count, DailyChart, dollars, measureColumns, MonthPicker, size, thisMonth, time, type Day, type FirmUsage, type Month } from './usage'
import { day } from './words'

const CHARTS: { key: keyof Omit<Day, 'day'>; label: string; show: (n: number) => string }[] = [
  { key: 'ai_cost_micro_usd', label: 'AI cost', show: dollars },
  { key: 'requests', label: 'Requests', show: count },
  { key: 'cpu_ms', label: 'Web CPU', show: time },
  { key: 'job_ms', label: 'Job time', show: time },
]

export function UsagePage({ openFirm }: { openFirm: (id: string) => void }) {
  const [month, setMonth] = useState(thisMonth)
  const [chart, setChart] = useState(0)
  const { data, error, again } = useLoad(() => get<Month>(`/admin-api/usage?month=${month}`), `usage${month}`)
  const rows = data?.firms ?? []
  const sum = (key: 'billable_clients' | 'ai_cost_micro_usd' | 'ai_calls' | 'storage_bytes' | 'requests' | 'errors' | 'job_ms' | 'jobs_failed') => rows.reduce((total, f) => total + f[key], 0)
  const shown = CHARTS[chart]!

  const columns: Column<FirmUsage>[] = [
    { key: 'name', label: 'Firm', value: (f) => f.name, cell: (f) => <button className="link" onClick={() => openFirm(f.firm_id)}>{f.name}</button> },
    { key: 'billable', label: 'Billable clients', kind: 'number', value: (f) => f.billable_clients, cell: (f) => count(f.billable_clients), total: (all) => count(all.reduce((n, f) => n + f.billable_clients, 0)) },
    ...measureColumns<FirmUsage>(),
  ]

  return (
    <Page
      title="Usage"
      about={data && (data.since ? `Usage has been counted since ${day(data.since)}. Nothing before that exists.` : 'No usage has been counted yet. It starts when the firm app runs with this version.')}
      side={
        <>
          <MonthPicker month={month} onChange={setMonth} />
          <button onClick={again}>Refresh</button>
        </>
      }
    >
      <Problem message={error} />
      {data && (
        <Figures
          items={[
            ['Billable clients', count(sum('billable_clients')), 'had a change this month'],
            ['AI cost', dollars(sum('ai_cost_micro_usd')), `${count(sum('ai_calls'))} calls`],
            ['Files stored', size(sum('storage_bytes')), 'as of now'],
            ['Requests', count(sum('requests')), `${count(sum('errors'))} errors`],
            ['Background work', time(sum('job_ms')), `${count(sum('jobs_failed'))} failed`],
          ]}
        />
      )}
      <Panel
        title={`${shown.label} each day`}
        side={
          <span className="pick" role="group" aria-label="What to chart">
            {CHARTS.map((c, i) => (
              <button key={c.key} aria-pressed={i === chart} onClick={() => setChart(i)}>
                {c.label}
              </button>
            ))}
          </span>
        }
      >
        <DailyChart month={month} days={data?.days ?? []} pick={(d) => d[shown.key]} show={shown.show} label={shown.label} />
      </Panel>
      <Section title="Firms">
        <DataTable name={`Firm usage ${month}`} columns={columns} rows={data?.firms ?? null} rowKey={(f) => f.firm_id} start={{ key: 'ai_cost_micro_usd', down: true }} empty="No firms yet. Create the first one under Firms." />
      </Section>
    </Page>
  )
}
