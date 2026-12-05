import { useEffect, useState } from 'react'
import { Activity } from './Activity'
import { ApiError, get, post, type Person } from './api'
import { FirmPage } from './FirmPage'
import { Firms } from './Firms'
import { Home } from './Home'
import { Jobs } from './Jobs'
import { PeopleTable } from './PeopleTable'
import { SignIn } from './SignIn'
import { Card, Problem, useLoad } from './ui'

type Session = 'checking' | 'signed-out' | 'needs-code' | 'needs-enrolment' | 'in'
type View = { at: 'home' } | { at: 'firms' } | { at: 'firm'; id: string } | { at: 'people' } | { at: 'activity' } | { at: 'jobs' }

const START = { 'signed-out': 'password', 'needs-code': 'code', 'needs-enrolment': 'enrol' } as const

function People() {
  const { data, error, again } = useLoad(() => get<{ people: Person[] }>('/admin-api/people'), 'people')
  return (
    <>
      <h1>People</h1>
      <Problem message={error} />
      <Card title="Everyone across firms">
        <PeopleTable people={data?.people ?? []} withFirm onChanged={again} />
      </Card>
    </>
  )
}

export function App() {
  const [session, setSession] = useState<Session>('checking')
  const [view, setView] = useState<View>({ at: 'home' })

  function check() {
    get('/admin-api/me').then(
      () => setSession('in'),
      (e: ApiError) => setSession(e.code === 'mfa_required' ? 'needs-code' : e.code === 'mfa_enrolment_required' ? 'needs-enrolment' : 'signed-out'),
    )
  }
  useEffect(check, [])

  if (session === 'checking') return <p className="gate muted">Opening…</p>
  if (session !== 'in') return <SignIn key={session} start={START[session]} onDone={check} />

  const nav = (label: string, at: 'home' | 'firms' | 'people' | 'activity' | 'jobs') => (
    <button aria-current={view.at === at || (at === 'firms' && view.at === 'firm') ? 'page' : undefined} onClick={() => setView({ at })}>
      {label}
    </button>
  )
  return (
    <div className="shell">
      <nav className="rail">
        <b>AutoCA admin</b>
        {nav('Home', 'home')}
        {nav('Firms', 'firms')}
        {nav('People', 'people')}
        {nav('Activity', 'activity')}
        {nav('Jobs', 'jobs')}
        <button onClick={() => void post('/auth/logout/').then(() => setSession('signed-out'))}>Sign out</button>
      </nav>
      <main>
        {view.at === 'home' && <Home open={(id) => setView({ at: 'firm', id })} />}
        {view.at === 'firms' && <Firms open={(id) => setView({ at: 'firm', id })} />}
        {view.at === 'firm' && <FirmPage id={view.id} back={() => setView({ at: 'firms' })} />}
        {view.at === 'people' && <People />}
        {view.at === 'jobs' && <Jobs />}
        {view.at === 'activity' && (
          <>
            <h1>Activity</h1>
            <Activity />
          </>
        )}
      </main>
    </div>
  )
}
