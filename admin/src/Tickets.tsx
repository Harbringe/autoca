import { useState } from 'react'
import { byNeed, COLUMNS, overdue, span, useDesk, type Ticket } from './desk'
import { DataTable } from './table'
import { Figures, Page, Problem } from './ui'
import { count } from './usage'

const VIEWS = [
  ['us', 'Waiting for us', 'Nothing is waiting for an answer.'],
  ['mine', 'Mine', 'You have no open tickets.'],
  ['firm', 'Waiting for the firm', 'No firm owes us an answer.'],
  ['done', 'Resolved', 'Nothing has been resolved yet.'],
  ['all', 'All', 'No firm has asked anything yet.'],
] as const
type View = (typeof VIEWS)[number][0]

export function Tickets({ me, open }: { me: string; open: (n: number) => void }) {
  const { data, error } = useDesk()
  const [view, setView] = useState<View>('us')
  const all = data?.tickets ?? []
  const shows: Record<View, (t: Ticket) => boolean> = {
    us: (t) => t.state === 'open',
    mine: (t) => t.state !== 'resolved' && t.assigned_to === me,
    firm: (t) => t.state === 'waiting',
    done: (t) => t.state === 'resolved',
    all: () => true,
  }
  const waiting = all.filter(shows.us)
  const rows = all.filter(shows[view])
  return (
    <Page title="Tickets" about="What firms have asked, the most pressing first.">
      <Problem message={error} />
      <Figures
        items={[
          ['Waiting for us', data ? count(waiting.length) : '…'],
          ['Over a day', data ? count(waiting.filter(overdue).length) : '…', 'without an answer'],
          ['Nobody on it', data ? count(all.filter((t) => t.state !== 'resolved' && !t.assigned_to).length) : '…'],
          ['Usual first reply', data ? (data.first_reply_seconds === null ? '—' : span(data.first_reply_seconds)) : '…', 'last 30 days'],
          ['Resolved', data ? count(Object.values(data.resolved_30d).reduce((n, v) => n + v, 0)) : '…', 'last 30 days'],
        ]}
      />
      <DataTable
        key={view}
        name="Tickets"
        search="Search tickets"
        rows={data ? (view === 'done' ? rows : byNeed(rows)) : null}
        rowKey={(t) => String(t.number)}
        empty={VIEWS.find(([v]) => v === view)![2]}
        filters={
          <div className="pick" role="group" aria-label="Show">
            {VIEWS.map(([v, label]) => (
              <button key={v} aria-pressed={v === view} onClick={() => setView(v)}>
                {label}
                {data && v !== 'all' && v !== 'done' ? ` (${all.filter(shows[v]).length})` : ''}
              </button>
            ))}
          </div>
        }
        columns={[COLUMNS.subject(open), COLUMNS.firm, COLUMNS.priority, ...(view === 'us' || view === 'firm' || view === 'done' ? [] : [COLUMNS.state]), ...(view === 'mine' ? [] : [COLUMNS.holder]), ...(view === 'done' || view === 'firm' ? [] : [COLUMNS.waited]), COLUMNS.updated]}
      />
    </Page>
  )
}
