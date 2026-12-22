// What the support pages share: a ticket's shape, its words, and the table both the queue and a firm's page show.
import { get } from './api'
import { byItself, useChanged } from './live'
import { DataTable, type Column } from './table'
import { Tag, useLoad } from './ui'
import { when, type Tone } from './words'

export type State = 'open' | 'waiting' | 'resolved'
export type Priority = 'low' | 'normal' | 'high' | 'urgent'
export interface Ticket {
  number: number
  subject: string
  topic: string
  priority: Priority
  state: State
  firm_id: string
  firm_name: string
  from_name: string
  from_email: string
  assigned_to: string | null
  assigned_name: string | null
  created_at: string
  updated_at: string
  waiting_since: string | null
  first_reply_at: string | null
  resolved_at: string | null
  /** When the person who asked last read our answers. */
  seen_at: string | null
}
export interface Holder {
  id: string
  name: string
}
export interface Desk {
  tickets: Ticket[]
  people: Holder[]
  resolved_30d: Record<string, number>
  first_reply_seconds: number | null
}

export const STATES: Record<State, [string, Tone]> = { open: ['Waiting for us', 'warn'], waiting: ['Waiting for the firm', 'info'], resolved: ['Resolved', 'good'] }
export const PRIORITIES: Record<Priority, [string, Tone]> = { urgent: ['Urgent', 'bad'], high: ['High', 'warn'], normal: ['Normal', 'plain'], low: ['Low', 'plain'] }
export const TOPICS: Record<string, string> = { problem: 'Problem', question: 'Question', billing: 'Billing', request: 'Request' }
const RANK: Priority[] = ['urgent', 'high', 'normal', 'low']

/** Seconds as a person says them: "40 min", "5 h", "3 days". */
export function span(seconds: number): string {
  const minutes = Math.max(0, Math.round(seconds / 60))
  if (minutes < 60) return `${minutes} min`
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h`
  return `${Math.floor(minutes / 1440)} days`
}
export const since = (iso: string) => span((Date.now() - new Date(iso).getTime()) / 1000)
const DAY = 86_400_000
export const overdue = (t: Ticket) => !!t.waiting_since && Date.now() - new Date(t.waiting_since).getTime() > DAY

/** What to pick up next: our turn before theirs, then the most urgent, then whoever has waited longest. */
export const byNeed = (tickets: Ticket[]) =>
  [...tickets].sort((a, b) =>
    Number(b.state === 'open') - Number(a.state === 'open') ||
    RANK.indexOf(a.priority) - RANK.indexOf(b.priority) ||
    (a.waiting_since ?? a.updated_at).localeCompare(b.waiting_since ?? b.updated_at))

export function useDesk(firm = '') {
  const loaded = useLoad(() => get<Desk>(byItself(`/admin-api/support/tickets${firm ? `?firm=${firm}` : ''}`)), `desk${firm}`)
  useChanged(loaded.again)
  return loaded
}

export const Waited = ({ t }: { t: Ticket }) => (t.waiting_since ? <span className={overdue(t) ? 'date bad-ink' : 'date'}>{since(t.waiting_since)}</span> : <span className="muted">—</span>)

export const COLUMNS = {
  subject: (open: (n: number) => void): Column<Ticket> => ({
    key: 'subject', label: 'Ticket', value: (t) => `#${t.number} ${t.subject}`,
    cell: (t) => <><button className="link" onClick={() => open(t.number)}>{t.subject}</button><div className="cell-sub">#{t.number}, {(TOPICS[t.topic] ?? t.topic).toLowerCase()}</div></>,
  }),
  firm: { key: 'firm', label: 'From', value: (t) => `${t.firm_name} ${t.from_name}`, cell: (t) => <>{t.firm_name}<div className="cell-sub">{t.from_name}</div></> } as Column<Ticket>,
  priority: { key: 'priority', label: 'Priority', value: (t) => PRIORITIES[t.priority][0], cell: (t) => <Tag tone={PRIORITIES[t.priority][1]}>{PRIORITIES[t.priority][0]}</Tag> } as Column<Ticket>,
  state: { key: 'state', label: 'Status', value: (t) => STATES[t.state][0], cell: (t) => <Tag tone={STATES[t.state][1]}>{STATES[t.state][0]}</Tag> } as Column<Ticket>,
  holder: { key: 'holder', label: 'Assigned to', value: (t) => t.assigned_name ?? 'Nobody', cell: (t) => t.assigned_name ?? <span className="muted">Nobody</span> } as Column<Ticket>,
  waited: { key: 'waited', label: 'Waiting for us', value: (t) => t.waiting_since, cell: (t) => <Waited t={t} /> } as Column<Ticket>,
  updated: { key: 'updated', label: 'Last message', value: (t) => t.updated_at, cell: (t) => <span className="date">{when(t.updated_at)}</span> } as Column<Ticket>,
}

/** One firm's tickets, on that firm's page. */
export function FirmTickets({ firm, name, open }: { firm: string; name: string; open: (n: number) => void }) {
  const { data } = useDesk(firm)
  return (
    <DataTable name={`${name} tickets`} rows={data ? byNeed(data.tickets) : null} rowKey={(t) => String(t.number)} empty="This firm has not asked support anything yet."
      columns={[COLUMNS.subject(open), COLUMNS.priority, COLUMNS.state, COLUMNS.holder, COLUMNS.waited, COLUMNS.updated]} />
  )
}
