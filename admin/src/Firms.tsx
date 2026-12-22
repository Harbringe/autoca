import { useState } from 'react'
import { get, post, type Firm } from './api'
import { HEALTH, useHealth } from './health'
import { DataTable, type Column } from './table'
import { Form, OnceLink, Page, Problem, Tag, useLoad, useRun } from './ui'
import { count } from './usage'
import { day, when } from './words'

export const accessTag = (f: { is_active: boolean; read_only?: boolean }) =>
  !f.is_active ? <Tag tone="bad">Disabled</Tag> : f.read_only ? <Tag tone="warn">Read-only</Tag> : <Tag tone="good">Active</Tag>
const accessWord = (f: Firm) => (!f.is_active ? 'Disabled' : f.read_only ? 'Read-only' : 'Active')

export function Firms({ open }: { open: (id: string) => void }) {
  const { data, error, again } = useLoad(() => get<{ firms: Firm[] }>('/admin-api/firms'), 'firms')
  const { problem, run } = useRun(again)
  const health = useHealth()
  const [adding, setAdding] = useState(false)
  const [link, setLink] = useState('')

  const number = (key: 'people' | 'clients' | 'pending_invites', label: string): Column<Firm> => ({ key, label, kind: 'number', value: (f) => f[key], cell: (f) => count(f[key]), total: (all) => count(all.reduce((n, f) => n + f[key], 0)) })
  const columns: Column<Firm>[] = [
    { key: 'name', label: 'Firm', value: (f) => f.name, cell: (f) => <button className="link" onClick={() => open(f.id)}>{f.name}</button> },
    { key: 'access', label: 'Access', value: accessWord, cell: accessTag },
    {
      key: 'health',
      label: 'Health',
      value: (f) => (health.data?.firms[f.id] ? HEALTH[health.data.firms[f.id]!.state][0] : null),
      cell: (f) => {
        const h = health.data?.firms[f.id]
        return h ? <><Tag tone={HEALTH[h.state][1]}>{HEALTH[h.state][0]}</Tag>{h.reasons[0] && h.state !== 'off' && <div className="cell-sub">{h.reasons[0]}{h.reasons.length > 1 && `, and ${h.reasons.length - 1} more`}</div>}</> : '…'
      },
    },
    number('people', 'People'),
    number('pending_invites', 'Invitations waiting'),
    number('clients', 'Clients'),
    { key: 'trial', label: 'Trial ends', value: (f) => f.trial_ends_on ?? null, cell: (f) => <span className="date">{day(f.trial_ends_on ?? null)}</span> },
    { key: 'created', label: 'Created', value: (f) => f.created_at ?? null, cell: (f) => <span className="date">{day(f.created_at ?? null)}</span> },
    { key: 'last', label: 'Last activity', value: (f) => f.last_activity, cell: (f) => <span className="date">{when(f.last_activity)}</span> },
  ]

  return (
    <Page title="Firms" side={<button className="primary" onClick={() => setAdding(!adding)}>New firm</button>}>
      {link && <OnceLink label="The owner's invitation link" link={link} onClose={() => setLink('')} />}
      {adding && (
        <Form
          title="New firm"
          submit="Create and invite the owner"
          onCancel={() => setAdding(false)}
          fields={[
            { name: 'name', label: 'Firm name', required: true },
            { name: 'owner_name', label: "Owner's name" },
            { name: 'owner_email', label: "Owner's email", type: 'email', required: true },
          ]}
          onSubmit={async (values) => {
            if (await run(async () => setLink((await post<{ link: string }>('/admin-api/firms', values)).link))) setAdding(false)
          }}
        />
      )}
      <Problem message={problem || error || health.error} />
      <DataTable name="Firms" search="Search firms" columns={columns} rows={data?.firms ?? null} rowKey={(f) => f.id} start={{ key: 'name', down: false }} empty="No firms yet. Select New firm to create the first." />
    </Page>
  )
}
