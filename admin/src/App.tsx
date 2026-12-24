import { useEffect, useState } from 'react'
import { ActivityPage } from './Activity'
import { ApiError, get, post, type Person } from './api'
import { Billing } from './Billing'
import { FirmPage } from './FirmPage'
import { Firms } from './Firms'
import { Costs } from './Costs'
import { Home } from './Home'
import { Incidents } from './Incidents'
import { InvoicePage } from './InvoicePage'
import { Ledger } from './Ledger'
import { useQueue } from './live'
import { Notices } from './Notices'
import { PeopleTable } from './PeopleTable'
import { Plans } from './Plans'
import { Security } from './Security'
import { SetPassword } from './SetPassword'
import { Settings } from './Settings'
import { SignIn } from './SignIn'
import { SupportTeam } from './SupportTeam'
import { System } from './System'
import { TicketPage } from './TicketPage'
import { Tickets } from './Tickets'
import { Page, Problem, useLoad } from './ui'
import { UsagePage } from './UsagePage'

type Session = 'checking' | 'signed-out' | 'needs-code' | 'needs-enrolment' | 'in'
const START = { 'signed-out': 'password', 'needs-code': 'code', 'needs-enrolment': 'enrol' } as const

type Nav = ([string, string] | string)[]
/** All a support person has. The server refuses them everything else, whatever this list says. */
const DESK: Nav = [
  ['tickets', 'Tickets'],
  ['incidents', 'Incidents'],
]
const NAV: Nav = [
  ['home', 'Home'],
  ['firms', 'Firms'],
  ['people', 'People'],
  'Support',
  ...DESK,
  ['agents', 'Support team'],
  'Money',
  ['costs', 'Costs'],
  ['billing', 'Billing'],
  ['ledger', 'Ledger'],
  ['plans', 'Plans'],
  'Platform',
  ['activity', 'Activity'],
  ['security', 'Security'],
  ['usage', 'Usage'],
  ['system', 'System'],
  ['notices', 'Announcements'],
  ['settings', 'Settings'],
]

function People({ openFirm }: { openFirm: (id: string) => void }) {
  const { data, error, again } = useLoad(() => get<{ people: Person[] }>('/admin-api/people'), 'people')
  return (
    <Page title="People" about="Everyone across firms. Select Manage to change a role, reset a sign-in or remove someone.">
      <Problem message={error} />
      <PeopleTable people={data?.people ?? null} openFirm={openFirm} onChanged={again} />
    </Page>
  )
}

/** The address after # says which screen is open, so refresh, back and bookmarks work. */
export function useAddress(): [string[], (path: string) => void] {
  const read = () => location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)
  const [parts, setParts] = useState(read)
  useEffect(() => {
    const moved = () => {
      setParts(read())
      window.scrollTo?.(0, 0)
    }
    window.addEventListener('hashchange', moved)
    return () => window.removeEventListener('hashchange', moved)
  }, [])
  return [parts, (path) => (location.hash = `/${path}`)]
}

export function App() {
  const [session, setSession] = useState<Session>('checking')
  const [me, setMe] = useState({ id: '', role: '' })
  const [[wanted, id, tab], go] = useAddress()
  const waiting = useQueue(session === 'in')
  useEffect(() => {
    document.title = `${session === 'in' && waiting ? `(${waiting}) ` : ''}${me.role === 'support' ? 'AutoCA support' : 'AutoCA admin'}`
  }, [session, waiting, me.role])

  function check() {
    get<{ id: string; role: string }>('/admin-api/me').then(
      (who) => {
        setMe(who)
        setSession('in')
      },
      (e: ApiError) => setSession(e.code === 'mfa_required' ? 'needs-code' : e.code === 'mfa_enrolment_required' ? 'needs-enrolment' : 'signed-out'),
    )
  }
  useEffect(check, [])
  useEffect(() => {
    const out = () => setSession((s) => (s === 'in' ? 'signed-out' : s))
    addEventListener('signed-out', out)
    return () => removeEventListener('signed-out', out)
  }, [])

  if (wanted === 'set-password' && id) return <SetPassword key={id} token={id} onDone={() => { go(''); check() }} />
  if (session === 'checking') return <p className="gate muted">Opening…</p>
  if (session !== 'in') return <SignIn key={session} start={START[session]} onDone={check} />

  const owner = me.role === 'owner'
  const nav = owner ? NAV : DESK
  const at = owner ? (wanted ?? 'home') : DESK.some((n) => n[0] === wanted) ? wanted! : 'tickets'
  const openTicket = (number: number) => go(`tickets/${number}`)
  const openFirm = (firm: string) => go(`firms/${firm}`)
  const openInvoice = (invoice: string) => go(`invoices/${invoice}`)
  const section = at === 'invoices' ? 'billing' : at
  return (
    <div className="shell">
      <nav className="rail" aria-label="Main">
        <b>{owner ? 'AutoCA admin' : 'AutoCA support'}</b>
        {nav.map((n) =>
          typeof n === 'string' ? (
            <h3 key={n}>{n}</h3>
          ) : (
            <button key={n[0]} aria-current={section === n[0] ? 'page' : undefined} onClick={() => go(n[0])}>
              {n[1]}
              {n[0] === 'tickets' && waiting > 0 && <span className="badge" title="Waiting for us">{waiting}</span>}
            </button>
          ),
        )}
        <button className="out" onClick={() => void post('/auth/logout/').then(() => setSession('signed-out'))}>
          Sign out
        </button>
      </nav>
      <main key={`${at}/${id ?? ''}`}>
        {at === 'tickets' && !Number(id) && <Tickets me={me.id} open={openTicket} />}
        {at === 'tickets' && !!Number(id) && <TicketPage key={id} number={Number(id)} me={me.id} back={() => go('tickets')} openFirm={owner ? openFirm : undefined} />}
        {at === 'incidents' && <Incidents open={openTicket} />}
        {at === 'agents' && <SupportTeam />}
        {at === 'home' && <Home go={go} />}
        {at === 'firms' && !id && <Firms open={openFirm} />}
        {at === 'firms' && id && <FirmPage key={id} id={id} tab={tab} go={go} />}
        {at === 'people' && <People openFirm={openFirm} />}
        {at === 'billing' && <Billing openFirm={openFirm} openInvoice={openInvoice} />}
        {at === 'invoices' && id && <InvoicePage key={id} id={id} go={go} />}
        {at === 'costs' && <Costs openFirm={openFirm} />}
        {at === 'usage' && <UsagePage openFirm={openFirm} />}
        {at === 'ledger' && <Ledger />}
        {at === 'plans' && <Plans />}
        {at === 'activity' && <ActivityPage />}
        {at === 'security' && <Security openFirm={openFirm} />}
        {at === 'system' && <System />}
        {at === 'notices' && <Notices />}
        {at === 'settings' && <Settings />}
      </main>
    </div>
  )
}
