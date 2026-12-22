import { useState } from 'react'
import { get, post } from './api'
import { DataTable } from './table'
import { Form, OnceLink, Page, Problem, Tag, useLoad, useRun } from './ui'
import { count } from './usage'
import { when } from './words'

interface Agent {
  id: string
  name: string
  email: string
  is_active: boolean
  joined: boolean
  two_step: boolean
  last_login: string | null
  sessions: number
  open: number
}
type Step = 'enable' | 'disable' | 'password' | 'two-step'
const ASKS: Record<Step, (name: string) => [title: string, about: string, submit: string]> = {
  disable: (n) => [`Turn off ${n}’s access`, 'They are signed out now and cannot sign in. Their open tickets go back to nobody.', 'Turn off'],
  enable: (n) => [`Turn on ${n}’s access`, 'They can sign in again with the password and second step they had.', 'Turn on'],
  password: (n) => [`New password link for ${n}`, 'They are signed out and choose a new password from a one-time link.', 'Make the link'],
  'two-step': (n) => [`Reset ${n}’s two-step sign-in`, 'For a lost phone. They set it up again the next time they sign in.', 'Reset'],
}
const linkFrom = (token: string) => `${location.origin}/#/set-password/${token}`

export function SupportTeam() {
  const { data, error, again } = useLoad(() => get<{ agents: Agent[] }>('/admin-api/agents'), 'agents')
  const { problem, run } = useRun(again)
  const [adding, setAdding] = useState(false)
  const [asking, setAsking] = useState<[Agent, Step] | null>(null)
  const [link, setLink] = useState('')
  const [title, about, submit] = asking ? ASKS[asking[1]](asking[0].name) : []
  return (
    <Page title="Support team" about="People who can answer tickets. They sign in here with their own account and see only Tickets and Incidents: no firms, money or settings."
      side={!adding && <button className="primary" onClick={() => { setAdding(true); setAsking(null) }}>Add a person</button>}>
      <Problem message={problem || error} />
      {link && <OnceLink label="Link to choose a password" link={link} onClose={() => setLink('')} />}
      {adding && (
        <Form title="Add a person" about="They choose their own password from a one-time link, then set up two-step sign-in. Use an address with no AutoCA account." submit="Add and make the link" onCancel={() => setAdding(false)}
          fields={[{ name: 'name', label: 'Name, as firms will see it', required: true }, { name: 'email', label: 'Email', type: 'email', required: true }]}
          onSubmit={async (v) => { if (await run(async () => setLink(linkFrom((await post<{ token: string }>('/admin-api/agents', v)).token)))) setAdding(false) }} />
      )}
      {asking && (
        <Form key={asking[0].id + asking[1]} title={title} about={about} submit={submit!} danger={asking[1] === 'disable'} reason onCancel={() => setAsking(null)}
          onSubmit={async (v) => {
            const [agent, step] = asking
            if (await run(async () => { const { token } = await post<{ token?: string }>(`/admin-api/agents/${agent.id}/${step}`, v); setLink(token ? linkFrom(token) : '') })) setAsking(null)
          }} />
      )}
      <DataTable<Agent>
        name="Support team"
        download={false}
        rows={data?.agents ?? null}
        rowKey={(a) => a.id}
        empty="Nobody yet. Until you add someone, tickets are yours to answer."
        columns={[
          { key: 'name', label: 'Person', value: (a) => `${a.name} ${a.email}`, cell: (a) => <>{a.name}<div className="cell-sub">{a.email}</div></> },
          { key: 'state', label: 'Access', value: (a) => String(a.is_active), cell: (a) => (!a.is_active ? <Tag tone="bad">Off</Tag> : a.joined ? <Tag tone="good">On</Tag> : <Tag tone="warn">Link not used yet</Tag>) },
          { key: 'two', label: 'Two-step sign-in', value: (a) => String(a.two_step), cell: (a) => <Tag tone={a.two_step ? 'good' : 'warn'}>{a.two_step ? 'On' : 'Not set up'}</Tag> },
          { key: 'last', label: 'Last sign-in', value: (a) => a.last_login, cell: (a) => <span className="date">{a.last_login ? when(a.last_login) : 'Never'}</span> },
          { key: 'sessions', label: 'Open sessions', kind: 'number', value: (a) => a.sessions, cell: (a) => count(a.sessions) },
          { key: 'open', label: 'Open tickets', kind: 'number', value: (a) => a.open, cell: (a) => count(a.open) },
          {
            key: 'do', label: '', kind: 'action',
            cell: (a) => {
              const ask = (step: Step) => { setAsking([a, step]); setAdding(false) }
              return a.is_active ? (
                <>
                  <button onClick={() => ask('password')}>Password link</button>{' '}
                  {a.two_step && <><button onClick={() => ask('two-step')}>Reset two-step</button>{' '}</>}
                  <button className="danger" onClick={() => ask('disable')}>Turn off</button>
                </>
              ) : <button onClick={() => ask('enable')}>Turn on</button>
            },
          },
        ]}
      />
    </Page>
  )
}
