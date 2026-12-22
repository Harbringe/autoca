import { useState } from 'react'
import { post } from './api'
import { byNeed, COLUMNS, overdue, since, useDesk, type Ticket } from './desk'
import { DataTable } from './table'
import { Page, Problem, Section, Tag, useRun } from './ui'
import { count } from './usage'

interface Load {
  id: string
  name: string
  open: Ticket[]
  resolved: number
}
const longest = (tickets: Ticket[]) => tickets.map((t) => t.waiting_since).filter((w) => w !== null).sort()[0] ?? null

/** Who has what. The same tickets as the queue, seen by person. */
export function Incidents({ open }: { open: (n: number) => void }) {
  const { data, error, again } = useDesk()
  const { problem, run } = useRun(again)
  const [who, setWho] = useState<string | null>(null)
  const live = data?.tickets.filter((t) => t.state !== 'resolved') ?? []
  const loads: Load[] | null = data && [
    { id: '', name: 'Nobody', open: live.filter((t) => !t.assigned_to), resolved: data.resolved_30d[''] ?? 0 },
    ...data.people.map((p) => ({ ...p, open: live.filter((t) => t.assigned_to === p.id), resolved: data.resolved_30d[p.id] ?? 0 })),
  ]
  const chosen = loads?.find((l) => l.id === who)
  // Tickets nobody has come first; they are the ones that get lost.
  const rows = byNeed(chosen ? chosen.open : live).sort((a, b) => Number(!!a.assigned_to) - Number(!!b.assigned_to))

  return (
    <Page title="Incidents" about="Every open ticket and who has it. Give a ticket to someone else in the last column.">
      <Problem message={problem || error} />
      <Section title="Who has what">
        <DataTable<Load>
          name="Who has what"
          download={false}
          rows={loads}
          rowKey={(l) => l.id || 'nobody'}
          columns={[
            { key: 'name', label: 'Person', value: (l) => l.name, cell: (l) => <button className="link" onClick={() => setWho(l.id)}>{l.name}</button> },
            { key: 'open', label: 'Open', kind: 'number', value: (l) => l.open.length, cell: (l) => count(l.open.length), total: (all) => count(all.reduce((n, l) => n + l.open.length, 0)) },
            { key: 'us', label: 'Waiting for us', kind: 'number', value: (l) => l.open.filter((t) => t.state === 'open').length, cell: (l) => count(l.open.filter((t) => t.state === 'open').length), total: (all) => count(all.reduce((n, l) => n + l.open.filter((t) => t.state === 'open').length, 0)) },
            { key: 'urgent', label: 'Urgent', kind: 'number', value: (l) => l.open.filter((t) => t.priority === 'urgent').length, cell: (l) => { const n = l.open.filter((t) => t.priority === 'urgent').length; return n ? <Tag tone="bad">{count(n)}</Tag> : '0' }, total: (all) => count(all.reduce((n, l) => n + l.open.filter((t) => t.priority === 'urgent').length, 0)) },
            { key: 'late', label: 'Over a day', kind: 'number', value: (l) => l.open.filter(overdue).length, cell: (l) => count(l.open.filter(overdue).length), total: (all) => count(all.reduce((n, l) => n + l.open.filter(overdue).length, 0)) },
            { key: 'longest', label: 'Longest wait', kind: 'number', value: (l) => { const w = longest(l.open); return w ? -new Date(w).getTime() : null }, cell: (l) => { const w = longest(l.open); return w ? since(w) : '—' } },
            { key: 'done', label: 'Resolved, 30 days', kind: 'number', value: (l) => l.resolved, cell: (l) => count(l.resolved), total: (all) => count(all.reduce((n, l) => n + l.resolved, 0)) },
          ]}
        />
      </Section>
      <Section title={chosen ? (chosen.id ? `With ${chosen.name}` : 'With nobody') : 'Open tickets'} side={chosen && <button onClick={() => setWho(null)}>Show everyone</button>}>
        <DataTable
          key={who}
          name="Incidents"
          search="Search open tickets"
          rows={data ? rows : null}
          rowKey={(t) => String(t.number)}
          empty={chosen ? 'No open tickets here.' : 'No open tickets.'}
          columns={[
            COLUMNS.subject(open), COLUMNS.firm, COLUMNS.priority, COLUMNS.state, COLUMNS.waited,
            {
              ...COLUMNS.holder,
              cell: (t) => (
                <select aria-label={`Assign #${t.number}`} value={t.assigned_to ?? ''} onChange={(e) => void run(() => post(`/admin-api/support/tickets/${t.number}/change`, { assigned_to: e.target.value }))}>
                  <option value="">Nobody</option>
                  {data?.people.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                  {/* Someone who has since left the desk must still read as who has it. */}
                  {t.assigned_to && !data?.people.some((p) => p.id === t.assigned_to) && <option value={t.assigned_to}>{t.assigned_name}</option>}
                </select>
              ),
            },
          ]}
        />
      </Section>
    </Page>
  )
}
