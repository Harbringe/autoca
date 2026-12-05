import { useState } from 'react'
import { post, ROLES, type Person } from './api'
import { OnceLink, Problem, Reason, Table } from './ui'

type Step = 'reset-password' | 'reset-two-step' | 'disable' | 'enable' | 'remove' | 'role' | 'make-owner'

const TITLES: Record<Step, string> = {
  'reset-password': 'Reset the password of',
  'reset-two-step': 'Reset the two-step sign-in of',
  disable: 'Disable',
  enable: 'Enable',
  remove: 'Remove',
  role: 'Change the role of',
  'make-owner': 'Make this person the owner:',
}

export function PeopleTable({ people, withFirm, onChanged }: { people: Person[]; withFirm?: boolean; onChanged: () => void }) {
  const [asking, setAsking] = useState<{ step: Step; person: Person; role?: string } | null>(null)
  const [link, setLink] = useState<{ link: string; email: string } | null>(null)
  const [problem, setProblem] = useState('')

  async function run(work: () => Promise<unknown>) {
    setProblem('')
    setAsking(null)
    try {
      await work()
    } catch (e) {
      setProblem((e as Error).message)
    }
    onChanged()
  }

  const memberPath = (p: Person, step: string) => `/admin-api/firms/${p.firm_id}/members/${p.membership_id}/${step}`

  function confirm(reason: string) {
    const { step, person, role } = asking!
    void run(async () => {
      if (step === 'reset-password') {
        const made = await post<{ link: string }>(`/admin-api/users/${person.user_id}/reset-password`, { reason })
        setLink({ link: made.link, email: person.email })
      } else if (step === 'role') await post(memberPath(person, 'role'), { role, reason })
      else if (step === 'reset-two-step') await post(`/admin-api/users/${person.user_id}/reset-two-step`, { reason })
      else await post(memberPath(person, step), { reason })
    })
  }

  return (
    <>
      {link && <OnceLink label={`Password reset link for ${link.email}`} link={link.link} onClose={() => setLink(null)} />}
      {asking && <Reason title={`${TITLES[asking.step]} ${asking.person.email}`} onSubmit={confirm} onCancel={() => setAsking(null)} />}
      <Problem message={problem} />
      <Table head={['Person', ...(withFirm ? ['Firm'] : []), 'Role', 'Two-step', 'State', 'Actions']} empty={!people.length}>
        {people.map((p) => (
          <tr key={p.membership_id}>
            <td>
              {p.full_name || p.email}
              <div className="muted">{p.email}</div>
            </td>
            {withFirm && <td>{p.firm_name}</td>}
            <td>
              {p.is_owner ? (
                'Owner'
              ) : (
                <select aria-label={`Role of ${p.email}`} value={p.role} onChange={(e) => setAsking({ step: 'role', person: p, role: e.target.value })}>
                  {ROLES.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              )}
            </td>
            <td>
              <span className={p.two_step ? 'tag' : 'tag warn'}>{p.two_step ? 'On' : 'Not set up'}</span>
            </td>
            <td>
              <span className={p.is_active ? 'tag' : 'tag warn'}>{p.is_active ? 'Active' : 'Disabled'}</span>
            </td>
            <td>
              <div className="row">
                <button onClick={() => setAsking({ step: 'reset-password', person: p })}>Reset password</button>
                <button onClick={() => setAsking({ step: 'reset-two-step', person: p })}>Reset two-step</button>
                {!p.is_owner && (
                  <>
                    <button onClick={() => setAsking({ step: 'make-owner', person: p })}>Make owner</button>
                    <button onClick={() => setAsking({ step: p.is_active ? 'disable' : 'enable', person: p })}>{p.is_active ? 'Disable' : 'Enable'}</button>
                    <button className="danger" onClick={() => setAsking({ step: 'remove', person: p })}>
                      Remove
                    </button>
                  </>
                )}
              </div>
            </td>
          </tr>
        ))}
      </Table>
    </>
  )
}
