import { useState, type FormEvent } from 'react'
import { get, post, type Firm } from './api'
import { Card, OnceLink, Problem, Table, useLoad, when } from './ui'

const BLANK = { name: '', owner_name: '', owner_email: '' }

export function Firms({ open }: { open: (id: string) => void }) {
  const { data, error, again } = useLoad(() => get<{ firms: Firm[] }>('/admin-api/firms'), 'firms')
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState(BLANK)
  const [problem, setProblem] = useState('')
  const [link, setLink] = useState('')
  const [search, setSearch] = useState('')
  const shown = (data?.firms ?? []).filter((f) => f.name.toLowerCase().includes(search.toLowerCase()))

  async function create(event: FormEvent) {
    event.preventDefault()
    setProblem('')
    try {
      const made = await post<{ link: string }>('/admin-api/firms', form)
      setLink(made.link)
      setAdding(false)
      setForm(BLANK)
      again()
    } catch (e) {
      setProblem((e as Error).message)
    }
  }

  const field = (key: keyof typeof BLANK, label: string, type = 'text') => (
    <label>
      {label}
      <input type={type} required={key !== 'owner_name'} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </label>
  )

  return (
    <>
      <div className="row spread">
        <h1>Firms</h1>
        <span className="row">
          <input aria-label="Search firms" placeholder="Search firms" value={search} onChange={(e) => setSearch(e.target.value)} />
          <button className="primary" onClick={() => setAdding(!adding)}>
            New firm
          </button>
        </span>
      </div>
      {link && <OnceLink label="The owner's invitation link" link={link} onClose={() => setLink('')} />}
      {adding && (
        <Card title="New firm">
          <form className="row" onSubmit={create}>
            {field('name', 'Firm name')}
            {field('owner_name', "Owner's name")}
            {field('owner_email', "Owner's email", 'email')}
            <button className="primary">Create and invite the owner</button>
          </form>
          <Problem message={problem} />
        </Card>
      )}
      <Problem message={error} />
      <Card title="All firms">
        <Table head={['Firm', 'Access', 'People', 'Invitations waiting', 'Clients', 'Last activity']} empty={!!data && !shown.length}>
          {shown.map((f) => (
            <tr key={f.id}>
              <td>
                <button className="link" onClick={() => open(f.id)}>
                  {f.name}
                </button>
              </td>
              <td>
                <span className={f.is_active ? 'tag' : 'tag bad'}>{f.is_active ? 'Active' : 'Disabled'}</span>
              </td>
              <td>{f.people}</td>
              <td>{f.pending_invites}</td>
              <td>{f.clients}</td>
              <td>{when(f.last_activity)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  )
}
