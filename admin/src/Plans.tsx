import { useState } from 'react'
import { get, post, type Plan } from './api'
import { money } from './money'
import { DataTable } from './table'
import { Form, Page, Problem, Tag, useLoad, useRun } from './ui'
import { count } from './usage'
import { day } from './words'

export function Plans() {
  const { data, error, again } = useLoad(() => get<{ plans: Plan[] }>('/admin-api/billing'), 'plans')
  const { problem, run } = useRun(again)
  const [editing, setEditing] = useState<Plan | 'new' | null>(null)
  const plans = data?.plans ?? []
  const from = editing === 'new' ? null : editing
  const latest = (p: Plan) => !plans.some((o) => o.name === p.name && o.version > p.version)
  const rupeesOf = (paise: number | undefined) => (paise === undefined ? '' : (paise / 100).toFixed(2))
  const bare = (column: ReturnType<typeof money<Plan>>) => ({ ...column, total: undefined })
  return (
    <Page title="Plans" about="A price change makes a new version. Firms stay on the version they have until you move them, on their Billing tab." side={<button className="primary" onClick={() => setEditing('new')}>New plan</button>}>
      <Problem message={problem || error} />
      {editing && (
        <Form
          key={from?.id ?? 'new'}
          title={from ? `New price for ${from.name}` : 'New plan'}
          submit={from ? `Save as version ${from.version + 1}` : 'Create plan'}
          onCancel={() => setEditing(null)}
          fields={[
            from ? { name: 'name', label: '', type: 'hidden', value: from.name } : { name: 'name', label: 'Plan name', required: true },
            { name: 'per_client', label: 'Per billable client a month, ₹', type: 'money', value: rupeesOf(from?.per_client_paise), required: true },
            { name: 'minimum', label: 'Minimum a month, ₹', type: 'money', value: rupeesOf(from?.minimum_paise) },
            { name: 'included_clients', label: 'Clients included free', type: 'number', value: from?.included_clients ?? '' },
          ]}
          onSubmit={async (v) => {
            if (await run(() => post('/admin-api/plans', v))) setEditing(null)
          }}
        />
      )}
      <DataTable
        name="Plans"
        rows={data ? plans : null}
        rowKey={(p) => p.id}
        empty="No plans yet. Select New plan to set your first price."
        columns={[
          { key: 'name', label: 'Plan', value: (p) => p.name, cell: (p) => p.name },
          { key: 'version', label: 'Version', kind: 'number', value: (p) => p.version, cell: (p) => p.version },
          bare(money('per', 'Per billable client', (p) => p.per_client_paise)),
          bare(money('minimum', 'Minimum a month', (p) => p.minimum_paise)),
          { key: 'included', label: 'Clients included', kind: 'number', value: (p) => p.included_clients, cell: (p) => count(p.included_clients) },
          { key: 'at', label: 'Set on', value: (p) => p.at, cell: (p) => <span className="date">{day(p.at)}</span> },
          { key: 'state', label: 'State', value: (p) => (latest(p) ? 'Current' : 'Earlier'), cell: (p) => <Tag tone={latest(p) ? 'good' : 'plain'}>{latest(p) ? 'Current' : 'Earlier'}</Tag> },
          { key: 'do', label: '', kind: 'action', cell: (p) => latest(p) && <button onClick={() => setEditing(p)}>Change price</button> },
        ]}
      />
    </Page>
  )
}
