import { useState } from 'react'
import { get, type Job } from './api'
import { Card, Problem, Table, useLoad } from './ui'
import { COLUMNS, count, DailyChart, dollars, Figures, MonthPicker, size, thisMonth, time, type Column, type Day, type Month } from './usage'

const CHARTS: { key: keyof Omit<Day, 'day'>; label: string; show: (n: number) => string }[] = [
  { key: 'ai_cost_micro_usd', label: 'AI cost', show: dollars },
  { key: 'requests', label: 'Requests', show: count },
  { key: 'cpu_ms', label: 'Web CPU', show: time },
  { key: 'job_ms', label: 'Job time', show: time },
]

export function Home({ open }: { open: (id: string) => void }) {
  const [month, setMonth] = useState(thisMonth)
  const [sort, setSort] = useState<Column['key']>('ai_cost_micro_usd')
  const [chart, setChart] = useState(0)
  const { data, error, again } = useLoad(() => get<Month>(`/admin-api/usage?month=${month}`), month)
  const jobs = useLoad(() => get<{ jobs: Job[] }>('/admin-api/jobs'), 'home-jobs')
  const firms = [...(data?.firms ?? [])].sort((a, b) => b[sort] - a[sort])
  const sum = (key: Column['key']) => firms.reduce((total, f) => total + f[key], 0)
  const failed = (jobs.data?.jobs ?? []).filter((j) => j.status === 'FAILED')
  const shown = CHARTS[chart]!

  return (
    <>
      <div className="row spread">
        <h1>Home</h1>
        <span className="row">
          <MonthPicker month={month} onChange={setMonth} />
          <button onClick={again}>Refresh</button>
        </span>
      </div>
      <Problem message={error} />
      {data && (
        <p className="muted">
          {data.since ? `Usage has been counted since ${data.since}. Nothing before that exists.` : 'No usage has been counted yet. It starts when the firm app runs with this version.'}
        </p>
      )}
      <Figures
        items={[
          ['Billable clients', count(sum('billable_clients')), 'had a change this month'],
          ['AI cost', dollars(sum('ai_cost_micro_usd')), `${count(sum('ai_calls'))} calls`],
          ['Files stored', size(sum('storage_bytes')), 'as of now'],
          ['Requests', count(sum('requests')), `${count(sum('errors'))} errors`],
          ['Background work', time(sum('job_ms')), failed.length ? `${failed.length} recent jobs failed` : 'no recent failures'],
        ]}
      />
      <Card
        title={`${shown.label} each day`}
        side={
          <span className="row">
            {CHARTS.map((c, i) => (
              <button key={c.key} aria-pressed={i === chart} onClick={() => setChart(i)}>
                {c.label}
              </button>
            ))}
          </span>
        }
      >
        <DailyChart days={data?.days ?? []} pick={(d) => d[shown.key]} show={shown.show} label={shown.label} />
      </Card>
      <Card title="Firms">
        <Table head={['Firm', 'Billable clients', ...COLUMNS.map((c) => c.label)]} empty={!!data && !firms.length} onHead={(label) => setSort(label === 'Billable clients' ? 'billable_clients' : (COLUMNS.find((c) => c.label === label)?.key ?? sort))}>
          {firms.map((f) => (
            <tr key={f.firm_id}>
              <td>
                <button className="link" onClick={() => open(f.firm_id)}>
                  {f.name}
                </button>
              </td>
              <td className="num">{count(f.billable_clients)}</td>
              {COLUMNS.map((c) => (
                <td key={c.key} className={c.key === sort ? 'num sorted' : 'num'}>
                  {c.show(f[c.key])}
                </td>
              ))}
            </tr>
          ))}
        </Table>
        <p className="muted">Select a column to rank by it. Money earned and server cost are not shown: billing is not built yet.</p>
      </Card>
    </>
  )
}
