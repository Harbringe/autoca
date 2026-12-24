import { useState } from 'react'
import { Activity } from './Activity'
import { download, get, post, ROLES, type ClientRow, type Firm, type Invite, type Limits, type Person } from './api'
import { FirmBilling } from './FirmBilling'
import { FirmTickets } from './desk'
import { FirmCosts } from './FirmCosts'
import { FirmLog } from './FirmLog'
import { accessTag } from './Firms'
import { FirmUsageTab } from './FirmUsageTab'
import { FirmHealth } from './health'
import { PeopleTable } from './PeopleTable'
import { DataTable, type Column } from './table'
import { Facts, Figures, Form, OnceLink, Page, Panel, Problem, Section, Tabs, Tag, useLoad, useRun } from './ui'
import { count } from './usage'
import { day, roleName, when } from './words'

interface Detail {
  firm: Firm
  people: Person[]
  invites: Invite[]
  limits: Limits
  clients: ClientRow[]
  access: { state: 'active' | 'read_only'; message: string; until: string | null }
  note: string
}
const TABS = [
  ['overview', 'Overview'],
  ['people', 'People'],
  ['clients', 'Clients'],
  ['usage', 'Usage'],
  ['costs', 'Costs'],
  ['billing', 'Billing'],
  ['log', 'Support'],
  ['activity', 'Activity'],
  ['access', 'Access and limits'],
] as const
type Tab = (typeof TABS)[number][0]

const CLIENTS: Column<ClientRow>[] = [
  { key: 'name', label: 'Client', value: (c) => c.name, cell: (c) => c.name },
  { key: 'lead', label: 'Lead', value: (c) => c.lead, cell: (c) => c.lead ?? '—' },
  ...(
    [
      ['team_size', 'People assigned'],
      ['bank_accounts', 'Bank accounts'],
      ['statements', 'Statements'],
    ] as const
  ).map(([key, label]): Column<ClientRow> => ({ key, label, kind: 'number', value: (c) => c[key], cell: (c) => count(c[key]), total: key === 'team_size' ? undefined : (all) => count(all.reduce((n, c) => n + c[key], 0)) })),
  { key: 'created', label: 'Added', value: (c) => c.created_at, cell: (c) => <span className="date">{day(c.created_at)}</span> },
]

export function FirmPage({ id, tab: wanted, go }: { id: string; tab?: string; go: (path: string) => void }) {
  const { data, error, again } = useLoad(() => get<Detail>(`/admin-api/firms/${id}`), `firm${id}`)
  const { problem, run } = useRun(again)
  const [asking, setAsking] = useState<'rename' | 'power' | 'invite' | 'sessions' | null>(null)
  const [link, setLink] = useState('')
  const [said, setSaid] = useState('')
  const tab: Tab = TABS.find(([key]) => key === wanted)?.[0] ?? 'overview'
  const path = `/admin-api/firms/${id}`

  if (!data) return error ? <Problem message={error} /> : <p className="muted">Opening the firm…</p>
  const { firm, access, limits } = data
  const readOnly = access.state === 'read_only'
  // A firm with no owner and none invited can only be given one; nobody else can be added until it has.
  const ownerless = !data.people.some((p) => p.is_owner) && !data.invites.some((i) => i.owner)
  const owner = data.people.find((p) => p.is_owner)

  const send = async (work: () => Promise<unknown>) => {
    setSaid('')
    if (await run(work)) setAsking(null)
  }

  return (
    <Page
      title={
        <>
          {firm.name} {accessTag({ is_active: firm.is_active, read_only: readOnly })}
        </>
      }
      about={<button className="link" onClick={() => go('firms')}>All firms</button>}
      side={
        <>
          <button onClick={() => setAsking('rename')}>Rename</button>
          <button className={firm.is_active ? 'danger' : 'primary'} onClick={() => setAsking('power')}>
            {firm.is_active ? 'Disable firm' : 'Enable firm'}
          </button>
        </>
      }
    >
      {!firm.is_active && <p className="told">Their people can sign in but see only this: {firm.suspended_message || 'This firm has been deactivated.'}</p>}
      {asking === 'power' && (
        <Form
          title={`${firm.is_active ? 'Disable' : 'Enable'} ${firm.name}`}
          about={firm.is_active ? 'Nobody in the firm can see or do anything, and its background work stops. Nothing is deleted.' : 'Everyone in the firm can work again.'}
          reason
          submit="Confirm"
          fields={firm.is_active ? [{ name: 'message', label: 'Message the firm will see', wide: true }] : undefined}
          onCancel={() => setAsking(null)}
          onSubmit={(v) => send(() => post(`${path}/${firm.is_active ? 'disable' : 'enable'}`, { reason: v.reason, message: v.message ?? '' }))}
        />
      )}
      {asking === 'rename' && (
        <Form title="Rename the firm" reason submit="Rename" fields={[{ name: 'name', label: 'New name', value: firm.name, required: true, wide: true }]} onCancel={() => setAsking(null)} onSubmit={(v) => send(() => post(`${path}/rename`, v))} />
      )}
      <Problem message={problem || error} />
      <Tabs tabs={TABS} at={tab} go={(t) => go(`firms/${id}/${t}`)} />

      {tab === 'overview' && (
        <>
          <Figures
            items={[
              ['People', count(data.people.length), limits.max_members ? `of ${count(limits.max_members)} allowed` : 'no limit'],
              ['Clients', count(data.clients.length), limits.max_clients ? `of ${count(limits.max_clients)} allowed` : 'no limit'],
              ['Bank accounts', count(data.clients.reduce((n, c) => n + c.bank_accounts, 0))],
              ['Statements', count(data.clients.reduce((n, c) => n + c.statements, 0))],
            ]}
          />
          <div className="halves">
            <FirmHealth id={id} />
            <Panel title="About this firm">
              <Facts
                rows={[
                  ['Owner', owner ? owner.full_name || owner.email : ownerless ? <Tag tone="bad">None</Tag> : <Tag tone="warn">Invited, not joined yet</Tag>],
                  ['Two-step sign-in', `${data.people.filter((p) => p.two_step).length} of ${data.people.length} people`],
                  ['Trial ends', day(limits.trial_ends_on)],
                  ['Created', day(firm.created_at ?? null)],
                  ['Last activity', when(firm.last_activity)],
                ]}
              />
            </Panel>
            <Panel title="Private note">
              <Form
                key={data.note}
                submit="Save note"
                fields={[{ name: 'text', label: 'Only you see this. The firm never does.', type: 'area', value: data.note }]}
                onSubmit={async (v) => {
                  if (await run(() => post(`${path}/note`, v))) setSaid('Note saved.')
                }}
              />
              {said && <p role="status" className="muted">{said}</p>}
            </Panel>
          </div>
        </>
      )}

      {tab === 'people' && (
        <>
          {link && <OnceLink label="Invitation link" link={link} onClose={() => setLink('')} />}
          {ownerless || asking === 'invite' ? (
            <Form
              title={ownerless ? 'Invite an owner' : 'Add a person'}
              about="They choose their own password from a one-time link. You never see or set it."
              submit="Create invitation"
              onCancel={ownerless ? undefined : () => setAsking(null)}
              fields={[
                { name: 'email', label: 'Email', type: 'email', required: true },
                { name: 'full_name', label: 'Name' },
                ownerless ? { name: 'role', label: '', type: 'hidden', value: 'OWNER' } : { name: 'role', label: 'Role', options: ROLES, value: 'STAFF' },
              ]}
              onSubmit={(v) => send(async () => setLink((await post<{ link: string }>(`${path}/invites`, v)).link))}
            />
          ) : null}
          <Section title="People" side={!ownerless && asking !== 'invite' && <button className="primary" onClick={() => setAsking('invite')}>Add a person</button>}>
            <PeopleTable people={data.people} onChanged={again} />
          </Section>
          {data.invites.length > 0 && (
            <Section title="Invitations waiting">
              <DataTable
                name="Invitations waiting"
                download={false}
                rows={data.invites}
                rowKey={(i) => i.id}
                columns={[
                  { key: 'email', label: 'Email', value: (i) => i.email, cell: (i) => i.email },
                  { key: 'role', label: 'Role', value: (i) => i.role, cell: (i) => (i.owner ? 'Owner' : roleName(i.role)) },
                  { key: 'state', label: 'State', value: (i) => i.state, cell: (i) => <Tag tone={i.state === 'expired' ? 'bad' : 'warn'}>{i.state === 'expired' ? 'Expired' : 'Waiting'}</Tag> },
                  { key: 'expires', label: 'Expires', value: (i) => i.expires_at, cell: (i) => <span className="date">{when(i.expires_at)}</span> },
                  {
                    key: 'do',
                    label: '',
                    kind: 'action',
                    cell: (i) => (
                      <>
                        <button onClick={() => void run(async () => setLink((await post<{ link: string }>(`${path}/invites/${i.id}/reissue`)).link))}>New link</button>{' '}
                        <button onClick={() => void run(() => post(`${path}/invites/${i.id}/revoke`))}>Cancel invitation</button>
                      </>
                    ),
                  },
                ]}
              />
            </Section>
          )}
        </>
      )}

      {tab === 'clients' && <DataTable name={`${firm.name} clients`} search="Search clients" columns={CLIENTS} rows={data.clients} rowKey={(c) => c.id} start={{ key: 'name', down: false }} empty="This firm has not added a client yet." />}
      {tab === 'usage' && <FirmUsageTab id={id} />}
      {tab === 'costs' && <FirmCosts id={id} name={firm.name} />}
      {tab === 'log' && (
        <>
          <Section title="Tickets">
            <FirmTickets firm={id} name={firm.name} open={(n) => go(`tickets/${n}`)} />
          </Section>
          <FirmLog id={id} name={firm.name} />
        </>
      )}
      {tab === 'billing' && <FirmBilling id={id} name={firm.name} go={go} />}
      {tab === 'activity' && <Activity firm={id} />}

      {tab === 'access' && (
        <div className="halves">
          <Panel title="What the firm can do" side={accessTag({ is_active: firm.is_active, read_only: readOnly })}>
            {readOnly && <p className="told">Read-only{access.until ? ` until ${day(access.until)}` : ' until you lift it'}. {access.message}</p>}
            <Form
              key={access.state}
              reason
              submit={readOnly ? 'Let them work again' : 'Make read-only'}
              about={readOnly ? 'Changes, uploads and background work carry on from where they stopped.' : 'They can sign in, look and download. Every change is refused and background work waits.'}
              fields={
                readOnly
                  ? [{ name: 'state', label: '', type: 'hidden', value: 'active' }]
                  : [
                      { name: 'state', label: '', type: 'hidden', value: 'read_only' },
                      { name: 'message', label: 'Message the firm will see', wide: true },
                      { name: 'until', label: 'Last day (empty: until you lift it)', type: 'date' },
                    ]
              }
              onSubmit={(v) => send(() => post(`${path}/access`, v))}
            />
          </Panel>
          <Panel title="Limits and trial">
            <Form
              key={JSON.stringify(limits)}
              reason
              submit="Save limits"
              about="Leave a box empty for no limit."
              fields={[
                { name: 'max_members', label: 'People allowed', type: 'number', value: limits.max_members },
                { name: 'max_clients', label: 'Clients allowed', type: 'number', value: limits.max_clients },
                { name: 'trial_ends_on', label: 'Trial ends on', type: 'date', value: limits.trial_ends_on },
              ]}
              onSubmit={(v) => send(() => post(`${path}/limits`, v))}
            />
          </Panel>
          <Panel title="Open sessions">
            <Form
              reason
              danger
              submit="Sign everyone out"
              about="Ends every open session in the firm, on every device. They can sign in again straight away."
              onSubmit={async (v) => {
                if (await run(async () => setSaid(`${(await post<{ ended: number }>(`${path}/end-sessions`, v)).ended} sessions ended.`))) setAsking(null)
              }}
            />
            {said && <p role="status" className="muted">{said}</p>}
          </Panel>
          <Panel title="Give them their data">
            <Form
              reason
              submit="Download everything"
              about="One zip with a spreadsheet for each kind of record and every file they uploaded. It holds their clients’ financial data, so send it only to the firm’s owner. A large firm can take a few minutes."
              onSubmit={(v) => run(() => download(`${path}/export`, v))}
            />
          </Panel>
        </div>
      )}
    </Page>
  )
}
