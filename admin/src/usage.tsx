// What was used, and how it is shown. Every figure here is measured by the app unless it says otherwise.

import type { ReactNode } from 'react'

export interface Counts {
  requests: number
  errors: number
  cpu_ms: number
  db_ms: number
  db_queries: number
  bytes_in: number
  bytes_out: number
  jobs: number
  jobs_failed: number
  job_ms: number
  job_cpu_ms: number
  uploads: number
  edits: number
  deletes: number
  ai_calls: number
  ai_failed: number
  ai_tokens: number
  ai_cost_micro_usd: number
  storage_bytes: number
}
export type FirmUsage = Counts & { firm_id: string; name: string; billable_clients: number }
export type ClientUsage = Counts & { client_id: string; name: string; billable: boolean }
export interface Day {
  day: string
  requests: number
  cpu_ms: number
  job_ms: number
  ai_cost_micro_usd: number
}
export interface Month {
  month: string
  since: string | null
  firms: FirmUsage[]
  days: Day[]
}

const whole = new Intl.NumberFormat('en-IN')
export const count = (n: number) => whole.format(n)
export const dollars = (micro: number) => `$${(micro / 1_000_000).toFixed(micro && micro < 10_000 ? 4 : 2)}`
export const size = (bytes: number) => {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit++
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`
}
export const time = (ms: number) => (ms < 1000 ? `${ms} ms` : ms < 120_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 60_000)} min`)

export type Column = { key: keyof Counts | 'billable_clients'; label: string; show: (n: number) => string }
export const COLUMNS: Column[] = [
  { key: 'ai_cost_micro_usd', label: 'AI cost', show: dollars },
  { key: 'ai_calls', label: 'AI calls', show: count },
  { key: 'ai_tokens', label: 'AI tokens', show: count },
  { key: 'storage_bytes', label: 'Files stored', show: size },
  { key: 'requests', label: 'Requests', show: count },
  { key: 'cpu_ms', label: 'Web CPU', show: time },
  { key: 'job_ms', label: 'Job time', show: time },
  { key: 'db_ms', label: 'Database time', show: time },
  { key: 'bytes_out', label: 'Data sent', show: size },
  { key: 'errors', label: 'Errors', show: count },
]

export const thisMonth = () => {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

export function MonthPicker({ month, onChange }: { month: string; onChange: (m: string) => void }) {
  return (
    <label className="inline">
      Month
      <input type="month" value={month} max={thisMonth()} onChange={(e) => e.target.value && onChange(e.target.value)} />
    </label>
  )
}

export const Figures = ({ items }: { items: [string, ReactNode, string?][] }) => (
  <div className="figures">
    {items.map(([label, value, note]) => (
      <div key={label}>
        <span className="muted">{label}</span>
        <b>{value}</b>
        {note && <span className="muted">{note}</span>}
      </div>
    ))}
  </div>
)

/** One bar a day. A single series, so the title names it and no legend is needed. */
export function DailyChart({ days, pick, show, label }: { days: Day[]; pick: (d: Day) => number; show: (n: number) => string; label: string }) {
  const max = Math.max(1, ...days.map(pick))
  if (!days.length) return <p className="muted">Nothing recorded this month.</p>
  return (
    <div>
      <div className="bars" role="img" aria-label={`${label} by day, highest ${show(max)}`}>
        {days.map((d) => (
          <span key={d.day} title={`${d.day}: ${show(pick(d))}`}>
            <i style={{ height: `${(pick(d) / max) * 100}%` }} />
          </span>
        ))}
      </div>
      <div className="row spread muted">
        <span>{days[0]!.day}</span>
        <span>highest {show(max)}</span>
        <span>{days[days.length - 1]!.day}</span>
      </div>
    </div>
  )
}
