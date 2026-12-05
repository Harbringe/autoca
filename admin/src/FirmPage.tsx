import { useState, type FormEvent } from 'react'
import { Activity } from './Activity'
import { get, post, ROLES, type ClientRow, type Firm, type Invite, type Limits, type Person } from './api'
import { LimitsCard } from './LimitsCard'
import { FirmUsageTab } from './FirmUsageTab'
import { PeopleTable } from './PeopleTable'
import { Card, OnceLink, Problem, Reason, Table, useLoad, when } from './ui'

interface Detail {
  firm: Firm
  people: Person[]
  invites: Invite[]
  limits: Limits
  clients: ClientRow[]
}

const BLANK = { email: '', full_name: '', role: 'STAFF' }

export function FirmPage({ id, back }: { id: string; back: () => void }) {
  const { data, error, again } = useLoad(() => get<Detail>(`/admin-api/firms/${id}`), id)
  const [asking, setAsking] = useState(false)
  const [link, setLink] = useState('')
  const [problem, setProblem] = useState('')
  const [invite, setInvite] = useState(BLANK)
  const [version, setVersion] = useState(0)
  const [tab, setTab] = useState<'overview' | 'usage'>('overview')
  const [name, setName] = useState<string | null>(null)

  function changed() {
    setVersion((n) => n + 1)
    again()
  }

  async function run(work: () => Promise<unknown>) {
    setProblem('')
    try {
      await work()
    } catch (e) {
      setProblem((e as Error).message)
    }
    changed()
  }

  if (!data) return <Problem message={error} />
  const { firm } = data
  // A firm with no owner and none invited can only be given one; nobody else can be added until it has.
  const ownerless = !data.people.some((p) => p.is_owner) && !data.invites.some((i) => i.owner)

  function send(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      setLink((await post<{ link: string }>(`/admin-api/firms/${id}/invites`, { ...invite, role: ownerless ? 'OWNER' : invite.role })).link)
      setInvite(BLANK)
    })
  }

  return (
    <>
      <div>
        <button className="link" onClick={back}>
          All firms
        </button>
      </div>
      <div className="row spread">
        <h1>
          {firm.name} <span className={firm.is_active ? 'tag' : 'tag bad'}>{firm.is_active ? 'Active' : 'Disabled'}</span>
        </h1>
        <button className={firm.is_active ? 'danger' : 'primary'} onClick={() => setAsking(true)}>
          {firm.is_active ? 'Disable firm' : 'Enable firm'}
        </button>
      </div>
      {!firm.is_active && firm.suspended_message && <p className="muted">Their people see: {firm.suspended_message}</p>}
      {asking && (
        <Reason
          title={`${firm.is_active ? 'Disable' : 'Enable'} ${firm.name}`}
          withMessage={firm.is_active}
          onCancel={() => setAsking(false)}
          onSubmit={(reason, message) => {
            setAsking(false)
            void run(() => post(`/admin-api/firms/${id}/${firm.is_active ? 'disable' : 'enable'}`, { reason, message }))
          }}
        />
      )}
      <Problem message={problem || error} />
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'overview'} onClick={() => setTab('overview')}>
          Overview
        </button>
        <button role="tab" aria-selected={tab === 'usage'} onClick={() => setTab('usage')}>
          Usage
        </button>
        <button onClick={() => setName(firm.name)}>Rename</button>
      </div>
      {name !== null && (
        <form
          className="once"
          aria-label="Rename the firm"
          onSubmit={(e) => {
            e.preventDefault()
            const form = new FormData(e.currentTarget)
            setName(null)
            void run(() => post(`/admin-api/firms/${id}/rename`, { name: form.get('name'), reason: form.get('reason') }))
          }}
        >
          <label>
            New name
            <input name="name" required defaultValue={name} />
          </label>
          <label>
            Reason, kept permanently
            <input name="reason" required />
          </label>
          <div className="row">
            <button className="primary">Rename</button>
            <button type="button" onClick={() => setName(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}
      {tab === 'usage' ? (
        <FirmUsageTab id={id} />
      ) : (
        <>
      {link && <OnceLink label="Invitation link" link={link} onClose={() => setLink('')} />}
      <Card title={ownerless ? 'Invite an owner' : 'Add a person'}>
        <form className="row" onSubmit={send}>
          <label>
            Email
            <input type="email" required value={invite.email} onChange={(e) => setInvite({ ...invite, email: e.target.value })} />
          </label>
          <label>
            Name
            <input value={invite.full_name} onChange={(e) => setInvite({ ...invite, full_name: e.target.value })} />
          </label>
          {!ownerless && (
          <label>
            Role
            <select value={invite.role} onChange={(e) => setInvite({ ...invite, role: e.target.value })}>
              {ROLES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          )}
          <button className="primary">Create invitation</button>
        </form>
        <p className="muted">They choose their own password from a one-time link. You never see or set it.</p>
      </Card>
      {data.invites.length > 0 && (
        <Card title="Invitations waiting">
          <Table head={['Email', 'Role', 'Expires', 'Actions']}>
            {data.invites.map((i) => (
              <tr key={i.id}>
                <td>{i.email}</td>
                <td>{i.owner ? 'Owner' : i.role}</td>
                <td>{when(i.expires_at)}</td>
                <td>
                  <div className="row">
                    <button onClick={() => void run(async () => setLink((await post<{ link: string }>(`/admin-api/firms/${id}/invites/${i.id}/reissue`)).link))}>New link</button>
                    <button onClick={() => void run(() => post(`/admin-api/firms/${id}/invites/${i.id}/revoke`))}>Cancel invitation</button>
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
      <Card title="People">
        <PeopleTable people={data.people} onChanged={changed} />
      </Card>
      <LimitsCard limits={data.limits} onSave={(body) => run(() => post(`/admin-api/firms/${id}/limits`, body))} />
      <Card title="Clients">
        <Table head={['Client', 'Lead', 'Assigned', 'Bank accounts', 'Statements', 'Added']} empty={!data.clients.length}>
          {data.clients.map((c) => (
            <tr key={c.id}>
              <td>{c.name}</td>
              <td>{c.lead ?? '—'}</td>
              <td>{c.team_size}</td>
              <td>{c.bank_accounts}</td>
              <td>{c.statements}</td>
              <td>{when(c.created_at)}</td>
            </tr>
          ))}
        </Table>
      </Card>
      <Activity key={version} firm={id} />
        </>
      )}
    </>
  )
}
