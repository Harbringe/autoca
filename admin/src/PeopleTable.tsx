import { useState } from 'react'
import { post, ROLES, type Person } from './api'
import { DataTable, type Column } from './table'
import { Form, OnceLink, Problem, Tag, useRun } from './ui'
import { roleName } from './words'

type Step = 'reset-password' | 'reset-two-step' | 'disable' | 'enable' | 'remove' | 'role' | 'make-owner'

const STEPS: Record<Step, [button: string, title: (who: string) => string, effect: string]> = {
  'reset-password': ['Reset password', (who) => `Reset the password of ${who}`, 'They are signed out everywhere. You get a one-time link to send them.'],
  'reset-two-step': ['Reset two-step', (who) => `Reset the two-step sign-in of ${who}`, 'They are signed out everywhere and set up a new authenticator when they next sign in.'],
  role: ['Change role', (who) => `Change the role of ${who}`, ''],
  'make-owner': ['Make owner', (who) => `Make ${who} the owner`, 'The present owner stays on as an administrator.'],
  disable: ['Disable', (who) => `Disable ${who}`, 'They cannot use the firm until you enable them again.'],
  enable: ['Enable', (who) => `Enable ${who}`, ''],
  remove: ['Remove', (who) => `Remove ${who}`, 'They leave the firm. The work they did stays.'],
}

export function PeopleTable({ people, openFirm, onChanged }: { people: Person[] | null; openFirm?: (id: string) => void; onChanged: () => void }) {
  const [managing, setManaging] = useState<string | null>(null)
  const [step, setStep] = useState<Step | null>(null)
  const [link, setLink] = useState<{ link: string; email: string } | null>(null)
  const { problem, run } = useRun(onChanged)

  function manage(id: string | null) {
    setManaging(id)
    setStep(null)
  }

  async function confirm(p: Person, values: Record<string, string>) {
    const { reason } = values
    const member = (what: string) => `/admin-api/firms/${p.firm_id}/members/${p.membership_id}/${what}`
    const done = await run(async () => {
      if (step === 'reset-password') setLink({ link: (await post<{ link: string }>(`/admin-api/users/${p.user_id}/reset-password`, { reason })).link, email: p.email })
      else if (step === 'reset-two-step') await post(`/admin-api/users/${p.user_id}/reset-two-step`, { reason })
      else if (step === 'role') await post(member('role'), { role: values.role, reason })
      else await post(member(step!), { reason })
    })
    if (done) manage(null)
  }

  const under = (p: Person) => {
    if (managing !== p.membership_id) return null
    if (step)
      return (
        <>
          <Problem message={problem} />
          <Form
            key={step}
            title={STEPS[step][1](p.email)}
            about={STEPS[step][2]}
            reason
            submit="Confirm"
            fields={step === 'role' ? [{ name: 'role', label: 'New role', options: ROLES, value: p.role }] : undefined}
            onSubmit={(values) => confirm(p, values)}
            onCancel={() => setStep(null)}
          />
        </>
      )
    // The owner is replaced, never disabled or removed: the firm must always have one.
    const steps: Step[] = p.is_owner ? ['reset-password', 'reset-two-step'] : ['role', 'reset-password', 'reset-two-step', 'make-owner', p.is_active ? 'disable' : 'enable', 'remove']
    return (
      <div className="row">
        {steps.map((s) => (
          <button key={s} className={s === 'remove' ? 'danger' : undefined} onClick={() => setStep(s)}>
            {STEPS[s][0]}
          </button>
        ))}
        {p.is_owner && <span className="muted">To disable or remove an owner, make someone else the owner first.</span>}
      </div>
    )
  }

  const role = (p: Person) => (p.is_owner ? 'Owner' : roleName(p.role))
  const columns: Column<Person>[] = [
    {
      key: 'person',
      label: 'Person',
      value: (p) => `${p.full_name} ${p.email}`.trim(),
      cell: (p) => (
        <>
          <div>{p.full_name || p.email}</div>
          {p.full_name && <div className="cell-sub">{p.email}</div>}
        </>
      ),
    },
    ...(openFirm ? [{ key: 'firm', label: 'Firm', value: (p: Person) => p.firm_name, cell: (p: Person) => <button className="link" onClick={() => openFirm(p.firm_id)}>{p.firm_name}</button> }] : []),
    { key: 'role', label: 'Role', value: role, cell: (p) => <span className="date">{role(p)}</span> },
    { key: 'two', label: 'Two-step sign-in', value: (p) => (p.two_step ? 'On' : 'Not set up'), cell: (p) => <Tag tone={p.two_step ? 'good' : 'warn'}>{p.two_step ? 'On' : 'Not set up'}</Tag> },
    { key: 'state', label: 'State', value: (p) => (p.is_active ? 'Active' : 'Disabled'), cell: (p) => <Tag tone={p.is_active ? 'good' : 'bad'}>{p.is_active ? 'Active' : 'Disabled'}</Tag> },
    {
      key: 'manage',
      label: '',
      kind: 'action',
      cell: (p) => {
        const open = managing === p.membership_id
        return (
          <button aria-expanded={open} aria-label={`Manage ${p.email}`} onClick={() => manage(open ? null : p.membership_id)}>
            {open ? 'Close' : 'Manage'}
          </button>
        )
      },
    },
  ]

  return (
    <>
      {link && <OnceLink label={`Password reset link for ${link.email}`} link={link.link} onClose={() => setLink(null)} />}
      <DataTable name="People" search="Search people" columns={columns} rows={people} rowKey={(p) => p.membership_id} under={under} empty="Nobody has joined yet." />
    </>
  )
}
