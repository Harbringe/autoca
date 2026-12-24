import { useEffect, useState } from 'react'
import { get, type Log } from './api'
import { DataTable, type Column } from './table'
import { Page, Problem, Tabs, Tag, useLoad } from './ui'
import { actionName, difference, when } from './words'

type Action = Log['actions'][number] & { key: string }
type Call = Log['requests'][number] & { key: string }

export function Activity({ firm = '' }: { firm?: string }) {
  const [typed, setTyped] = useState('')
  const [words, setWords] = useState('')
  const [tab, setTab] = useState<'you' | 'firms'>('you')
  // Ask once the typing stops, not at every letter.
  useEffect(() => {
    const timer = setTimeout(() => setWords(typed.trim()), 300)
    return () => clearTimeout(timer)
  }, [typed])
  const query = new URLSearchParams({ firm, q: words }).toString()
  const { data, error } = useLoad(() => get<Log>(`/admin-api/activity?${query}`), `activity${query}`)
  const keyed = <T,>(rows: T[] | undefined) => rows?.map((r, i) => ({ ...r, key: String(i) })) ?? null

  const time = { key: 'at', label: 'When', value: (r: { at: string }) => r.at, cell: (r: { at: string }) => <span className="date">{when(r.at)}</span> }
  const actions: Column<Action>[] = [
    time,
    { key: 'action', label: 'What you did', value: (a) => actionName(a.action), cell: (a) => actionName(a.action) },
    { key: 'target', label: 'To', value: (a) => a.target, cell: (a) => a.target || '—' },
    { key: 'change', label: 'What changed', value: (a) => difference(a.before, a.after), cell: (a) => difference(a.before, a.after) || '—' },
    { key: 'reason', label: 'Reason', value: (a) => a.reason, cell: (a) => a.reason || '—' },
  ]
  const calls: Column<Call>[] = [
    time,
    { key: 'who', label: 'Person', value: (r) => r.who, cell: (r) => r.who ?? '—' },
    ...(firm ? [] : [{ key: 'firm', label: 'Firm', value: (r: Call) => r.firm_name, cell: (r: Call) => r.firm_name ?? '—' }]),
    {
      key: 'what',
      label: 'What they did',
      value: (r) => `${r.what} ${r.method} ${r.path}`,
      cell: (r) => (
        <>
          <div>{r.what || 'Other'}</div>
          <div className="cell-sub">
            {r.method} {r.path}
          </div>
        </>
      ),
    },
    { key: 'status', label: 'Result', value: (r) => r.status, cell: (r) => <Tag tone={r.status >= 500 ? 'bad' : r.status >= 400 ? 'warn' : 'good'}>{r.status >= 500 ? `Failed (${r.status})` : r.status >= 400 ? `Refused (${r.status})` : 'Done'}</Tag> },
  ]
  const box = <input type="search" aria-label="Search activity" placeholder="Search activity" value={typed} onChange={(e) => setTyped(e.target.value)} />
  const capped = (n: number | undefined) => (data && n === data.shown ? `The newest ${data.shown} are shown. Search to find older ones. ` : '')

  return (
    <>
      <Tabs tabs={[['you', 'What you did'], ['firms', firm ? 'What the firm did' : 'What firms did']] as const} at={tab} go={setTab} />
      <Problem message={error} />
      {tab === 'you' ? (
        <DataTable name="Admin actions" columns={actions} rows={keyed(data?.actions)} rowKey={(r) => r.key} filters={box} empty={words ? `Nothing matches “${words}”.` : 'Nothing has been done yet.'} note={`${capped(data?.actions.length)}Kept permanently. Nothing here can be edited or removed.`} />
      ) : (
        <DataTable name="Firm activity" columns={calls} rows={keyed(data?.requests)} rowKey={(r) => r.key} filters={box} empty={words ? `Nothing matches “${words}”.` : 'Nothing in the last 30 days.'} note={`${capped(data?.requests.length)}Kept for 30 days.`} />
      )}
    </>
  )
}

export const ActivityPage = () => (
  <Page title="Activity" about="Every change you made, and every change firms made.">
    <Activity />
  </Page>
)
