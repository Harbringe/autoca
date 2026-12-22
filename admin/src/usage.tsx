// What was used, and how it is shown. Every figure here is measured by the app unless it says otherwise.

import { useState } from 'react'
import type { Column } from './table'
import { day } from './words'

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
/** Two units at most, padded, so a column of durations can be compared down its right edge. */
export const time = (ms: number) => {
  const s = Math.round(ms / 1000)
  const two = (n: number) => String(n).padStart(2, '0')
  if (ms > 0 && ms < 1000) return '< 1s'
  if (s < 60) return `${s}s`
  return s < 3600 ? `${Math.floor(s / 60)}m ${two(s % 60)}s` : `${Math.floor(s / 3600).toLocaleString('en-IN')}h ${two(Math.floor((s % 3600) / 60))}m`
}

/** How a measure is written on screen, and the unit it is divided into for sorting and for a downloaded file. */
export type Measure = { key: keyof Counts; label: string; show: (n: number) => string; per?: number; unit?: string }
const MB = 1024 * 1024
const inUsd = { show: dollars, per: 1_000_000, unit: 'USD' }
const inMb = { show: size, per: MB, unit: 'MB' }
const inSeconds = { show: time, per: 1000, unit: 'seconds' }
export const MEASURES: Measure[] = [
  { key: 'ai_cost_micro_usd', label: 'AI cost', ...inUsd },
  { key: 'ai_calls', label: 'AI calls', show: count },
  { key: 'ai_tokens', label: 'AI tokens', show: count },
  { key: 'storage_bytes', label: 'Files stored', ...inMb },
  { key: 'requests', label: 'Requests', show: count },
  { key: 'cpu_ms', label: 'Web CPU', ...inSeconds },
  { key: 'job_ms', label: 'Job time', ...inSeconds },
  { key: 'db_ms', label: 'Database time', ...inSeconds },
  { key: 'bytes_out', label: 'Data sent', ...inMb },
  { key: 'errors', label: 'Errors', show: count },
]
/** The same measures for a list of firms and a list of clients, each adding up at the foot. */
export const measureColumns = <T extends Counts>(): Column<T>[] =>
  MEASURES.map((m) => ({ key: m.key, label: m.label, kind: 'number', unit: m.unit, value: (r) => r[m.key] / (m.per ?? 1), cell: (r) => m.show(r[m.key]), total: (rows) => m.show(rows.reduce((sum, r) => sum + r[m.key], 0)) }))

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

/** One bar a day. A single series, so the title names it and no legend is needed. Point at a bar, or reach it with Tab, for its figure. */
export function DailyChart<D extends { day: string }>({ month, days, pick, show, label }: { month: string; days: D[]; pick: (d: D) => number; show: (n: number) => string; label: string }) {
  const [at, setAt] = useState<string | null>(null)
  if (!days.some((d) => pick(d))) return <p className="muted">Nothing recorded this month.</p>
  const max = Math.max(...days.map(pick))
  const [year, number] = month.split('-').map(Number) as [number, number]
  const known = new Map(days.map((d) => [d.day, pick(d)]))
  const all = Array.from({ length: new Date(year, number, 0).getDate() }, (_, i) => `${month}-${String(i + 1).padStart(2, '0')}`)
  return (
    <div>
      <div className="plot">
        <div className="scale" aria-hidden="true">
          <span>{show(max)}</span>
          <span>{show(Math.round(max / 2))}</span>
          <span>{show(0)}</span>
        </div>
        <div className="bars" role="group" aria-label={`${label} by day, highest ${show(max)}`}>
          {all.map((d) => (
            <button key={d} aria-label={`${day(d)}: ${show(known.get(d) ?? 0)}`} onMouseEnter={() => setAt(d)} onFocus={() => setAt(d)} onMouseLeave={() => setAt(null)} onBlur={() => setAt(null)}>
              <i style={{ height: `${((known.get(d) ?? 0) / max) * 100}%` }} />
            </button>
          ))}
        </div>
        <div className="axis">
          <span>{day(all[0]!)}</span>
          <span>{at ? <b>{`${day(at)}: ${show(known.get(at) ?? 0)}`}</b> : ''}</span>
          <span>{day(all[all.length - 1]!)}</span>
        </div>
      </div>
    </div>
  )
}
