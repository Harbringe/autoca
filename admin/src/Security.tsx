import { useState } from 'react'
import { get } from './api'
import { DataTable, type Column } from './table'
import { Figures, Page, Problem, Section, Tag, useLoad } from './ui'
import { count } from './usage'
import { roleName, when } from './words'

interface Account {
  email: string
  two_step: boolean
  last_login: string | null
  sessions: number
}
type Member = Account & { membership_id: string; full_name: string; firm_id: string; firm_name: string; role: string; is_active: boolean }

const shared = <T extends Account>(): Column<T>[] => [
  { key: 'two', label: 'Two-step sign-in', value: (p) => (p.two_step ? 'On' : 'Not set up'), cell: (p) => <Tag tone={p.two_step ? 'good' : 'warn'}>{p.two_step ? 'On' : 'Not set up'}</Tag> },
  { key: 'last', label: 'Last sign-in', value: (p) => p.last_login, cell: (p) => <span className="date">{p.last_login ? when(p.last_login) : 'Never'}</span> },
  { key: 'sessions', label: 'Open sessions', kind: 'number', value: (p) => p.sessions, cell: (p) => count(p.sessions) },
]

export function Security({ openFirm }: { openFirm: (id: string) => void }) {
  const { data, error, again } = useLoad(() => get<{ people: Member[]; operators: Account[] }>('/admin-api/security'), 'security')
  const [only, setOnly] = useState(false)
  const people = data?.people.filter((p) => p.is_active) ?? []
  const without = people.filter((p) => !p.two_step)
  return (
    <Page title="Security" about="Who can sign in, how well it is protected, and who is signed in now." side={<button onClick={again}>Refresh</button>}>
      <Problem message={error} />
      {data && (
        <Figures
          items={[
            ['Two-step sign-in on', `${count(people.length - without.length)} of ${count(people.length)}`, 'active people'],
            ['Owners without it', count(without.filter((p) => p.role === 'OWNER').length)],
            ['Open sessions', count(people.reduce((n, p) => n + p.sessions, 0)), 'in firms'],
            ['Admin accounts', count(data.operators.length), 'can use this console'],
          ]}
        />
      )}
      <Section title="People in firms">
        <DataTable<Member>
          name="Security"
          search="Search people"
          rows={data ? (only ? without : data.people) : null}
          rowKey={(p) => p.membership_id}
          empty={only ? 'Everyone has two-step sign-in.' : 'Nobody has joined a firm yet.'}
          filters={
            <label className="inline">
              <input type="checkbox" style={{ minHeight: 0 }} checked={only} onChange={(e) => setOnly(e.target.checked)} />
              Only those without two-step
            </label>
          }
          columns={[
            { key: 'person', label: 'Person', value: (p) => `${p.full_name} ${p.email}`.trim(), cell: (p) => <><div>{p.full_name || p.email}</div>{p.full_name && <div className="cell-sub">{p.email}</div>}</> },
            { key: 'firm', label: 'Firm', value: (p) => p.firm_name, cell: (p) => <button className="link" onClick={() => openFirm(p.firm_id)}>{p.firm_name}</button> },
            { key: 'role', label: 'Role', value: (p) => roleName(p.role), cell: (p) => <span className="date">{roleName(p.role)}</span> },
            ...shared<Member>(),
          ]}
        />
      </Section>
      <Section title="Admin accounts">
        <DataTable<Account> name="Admin accounts" download={false} rows={data?.operators ?? null} rowKey={(o) => o.email} columns={[{ key: 'email', label: 'Account', value: (o) => o.email, cell: (o) => o.email }, ...shared<Account>()]} />
      </Section>
    </Page>
  )
}
