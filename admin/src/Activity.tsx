import { useState } from 'react'
import { get, type Log } from './api'
import { Card, Problem, Table, useLoad, when } from './ui'

export function Activity({ firm = '' }: { firm?: string }) {
  const [words, setWords] = useState('')
  const query = new URLSearchParams({ firm, q: words }).toString()
  const { data, error } = useLoad(() => get<Log>(`/admin-api/activity?${query}`), query)
  return (
    <>
      <Card title="What you did" side={<input aria-label="Search activity" placeholder="Search" value={words} onChange={(e) => setWords(e.target.value)} />}>
        <Problem message={error} />
        <Table head={['When', 'Action', 'On', 'Reason']} empty={!!data && !data.actions.length}>
          {data?.actions.map((a, i) => (
            <tr key={i}>
              <td>{when(a.at)}</td>
              <td>{a.action}</td>
              <td>{a.target}</td>
              <td>{a.reason}</td>
            </tr>
          ))}
        </Table>
      </Card>
      <Card title="Requests, kept for 30 days">
        <Table head={['When', 'Who', 'Firm', 'Request', 'Result']} empty={!!data && !data.requests.length}>
          {data?.requests.map((r, i) => (
            <tr key={i}>
              <td>{when(r.at)}</td>
              <td>{r.who ?? '—'}</td>
              <td>{r.firm_name ?? '—'}</td>
              <td>
                {r.method} {r.path}
              </td>
              <td>{r.status}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  )
}
