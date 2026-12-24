import { get, post } from './api'
import { DataTable } from './table'
import { Form, Panel, Problem, Tag, useLoad, useRun } from './ui'
import { when, type Tone } from './words'

interface Entry {
  id: string
  at: string
  kind: 'call' | 'email' | 'problem' | 'note'
  text: string
  settled_at: string | null
}
const KINDS = [['call', 'Call'], ['email', 'Email'], ['problem', 'Problem'], ['note', 'Note']] as const
const kindName = (kind: string) => KINDS.find(([key]) => key === kind)?.[1] ?? kind
const state = (e: Entry): [string, Tone] => (e.kind !== 'problem' ? [kindName(e.kind), 'plain'] : e.settled_at ? ['Problem, settled', 'good'] : ['Open problem', 'bad'])

export function FirmLog({ id, name }: { id: string; name: string }) {
  const { data, error, again } = useLoad(() => get<{ log: Entry[] }>(`/admin-api/firms/${id}/log`), `firm-log${id}`)
  const { problem, run } = useRun(again)
  const path = `/admin-api/firms/${id}/log`
  return (
    <>
      <Problem message={problem || error} />
      <Panel title="Your own log">
        <Form key={data?.log.length} submit="Add entry" about="Only you see this. The firm never does."
          fields={[{ name: 'kind', label: 'What it was', options: KINDS }, { name: 'text', label: 'What happened', type: 'area', required: true }]}
          onSubmit={(v) => run(() => post(path, v))} />
      </Panel>
      <DataTable name={`${name} support log`} search="Search the log" rows={data?.log ?? null} rowKey={(e) => e.id} empty="Nothing logged yet."
        columns={[
          { key: 'at', label: 'When', value: (e) => e.at, cell: (e) => <span className="date">{when(e.at)}</span> },
          { key: 'kind', label: 'What', value: (e) => state(e)[0], cell: (e) => <Tag tone={state(e)[1]}>{state(e)[0]}</Tag> },
          { key: 'text', label: 'What happened', value: (e) => e.text, cell: (e) => <span style={{ whiteSpace: 'pre-line' }}>{e.text}</span> },
          { key: 'do', label: '', kind: 'action', cell: (e) => e.kind === 'problem' && !e.settled_at && <button onClick={() => void run(() => post(`${path}/${e.id}/settle`))}>Mark settled</button> },
        ]} />
    </>
  )
}
