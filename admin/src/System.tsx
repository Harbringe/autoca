import { useState } from 'react'
import { get, type Job } from './api'
import { DataTable } from './table'
import { Figures, Page, Problem, Tabs, Tag, useLoad } from './ui'
import { count, dollars, size, time } from './usage'
import { JOB_STATES, plain, when } from './words'

interface State {
  database_bytes: number
  tables: { name: string; bytes: number; rows: number }[]
  jobs: { waiting: number; running: number; failed_30d: number; oldest_waiting: string | null }
  failures: { kind: string; error_code: string; times: number; firms: number; last: string | null }[]
  ai: { today_micro_usd: number; month_micro_usd: number; failed: number; unpriced: number; budget_usd: number }
}
const state = (j: Job) => JOB_STATES[j.status] ?? ([plain(j.status), 'plain'] as const)
const took = (j: Job) => (j.finished_at ? Math.max(0, new Date(j.finished_at).getTime() - new Date(j.created_at).getTime()) : null)

export function System() {
  const { data, error, again } = useLoad(() => get<State>('/admin-api/system'), 'system')
  const jobs = useLoad(() => get<{ jobs: Job[]; shown: number }>('/admin-api/jobs'), 'jobs')
  const [tab, setTab] = useState<'jobs' | 'failures' | 'tables'>('jobs')
  const [status, setStatus] = useState('')
  return (
    <Page title="System" about="Background work, what is failing, and how big the database is." side={<button onClick={() => { again(); jobs.again() }}>Refresh</button>}>
      <Problem message={error || jobs.error} />
      {data && (
        <Figures
          items={[
            ['Jobs waiting', count(data.jobs.waiting), data.jobs.oldest_waiting ? `oldest since ${when(data.jobs.oldest_waiting)}` : `${count(data.jobs.running)} running`],
            ['Failed jobs', count(data.jobs.failed_30d), 'last 30 days'],
            ['AI spend today', dollars(data.ai.today_micro_usd), `${dollars(data.ai.month_micro_usd)} this month${data.ai.budget_usd ? ` of $${data.ai.budget_usd}` : ''}`],
            ['AI calls failed', count(data.ai.failed), data.ai.unpriced ? `this month; ${count(data.ai.unpriced)} calls have no price` : 'this month'],
            ['Database', size(data.database_bytes)],
          ]}
        />
      )}
      <Tabs tabs={[['jobs', 'Jobs'], ['failures', 'What is failing'], ['tables', 'Largest tables']] as const} at={tab} go={setTab} />
      {tab === 'jobs' && (
        <DataTable
          name="Jobs"
          search="Search jobs"
          rows={jobs.data ? jobs.data.jobs.filter((j) => !status || j.status === status) : null}
          rowKey={(j) => j.id}
          empty="No background work to show."
          note={jobs.data && jobs.data.jobs.length === jobs.data.shown ? `The newest ${jobs.data.shown} are shown.` : undefined}
          filters={
            <select aria-label="State" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">Any state</option>
              {Object.entries(JOB_STATES).map(([key, [label]]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          }
          columns={[
            { key: 'at', label: 'Asked for', value: (j) => j.created_at, cell: (j) => <span className="date">{when(j.created_at)}</span> },
            { key: 'firm', label: 'Firm', value: (j) => j.firm_name, cell: (j) => j.firm_name },
            { key: 'kind', label: 'Work', value: (j) => plain(j.kind), cell: (j) => plain(j.kind) },
            { key: 'state', label: 'State', value: (j) => state(j)[0], cell: (j) => <Tag tone={state(j)[1]}>{state(j)[0]}</Tag> },
            { key: 'why', label: 'What went wrong', value: (j) => (j.error_code ? plain(j.error_code) : ''), cell: (j) => (j.error_code ? plain(j.error_code) : '—') },
            { key: 'progress', label: 'Progress', kind: 'number', unit: '%', value: (j) => j.progress, cell: (j) => `${j.progress}%` },
            { key: 'took', label: 'Took', kind: 'number', unit: 'seconds', value: (j) => (took(j) === null ? null : took(j)! / 1000), cell: (j) => (took(j) === null ? '—' : time(took(j)!)), hint: 'From being asked for to finishing, waiting included' },
          ]}
        />
      )}
      {tab === 'failures' && (
        <DataTable
          name="Failures"
          rows={data?.failures ?? null}
          rowKey={(f) => f.kind + f.error_code}
          empty="No job has failed in the last 30 days."
          start={{ key: 'times', down: true }}
          columns={[
            { key: 'kind', label: 'Work', value: (f) => plain(f.kind), cell: (f) => plain(f.kind) },
            { key: 'why', label: 'What went wrong', value: (f) => plain(f.error_code || 'Not recorded'), cell: (f) => plain(f.error_code || 'Not recorded') },
            { key: 'times', label: 'Times', kind: 'number', value: (f) => f.times, cell: (f) => count(f.times), total: (all) => count(all.reduce((n, f) => n + f.times, 0)) },
            { key: 'firms', label: 'Firms', kind: 'number', value: (f) => f.firms, cell: (f) => count(f.firms) },
            { key: 'last', label: 'Last time', value: (f) => f.last, cell: (f) => <span className="date">{when(f.last)}</span> },
          ]}
        />
      )}
      {tab === 'tables' && (
        <DataTable
          name="Largest tables"
          rows={data?.tables ?? null}
          rowKey={(t) => t.name}
          start={{ key: 'bytes', down: true }}
          note="The 25 largest. Row counts are the database’s own estimate."
          columns={[
            { key: 'name', label: 'Table', value: (t) => t.name, cell: (t) => plain(t.name) },
            { key: 'rows', label: 'Rows, about', kind: 'number', value: (t) => t.rows, cell: (t) => count(t.rows) },
            { key: 'bytes', label: 'Size', kind: 'number', unit: 'MB', value: (t) => t.bytes / 1024 / 1024, cell: (t) => size(t.bytes) },
          ]}
        />
      )}
    </Page>
  )
}
