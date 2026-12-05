import { get, type Job } from './api'
import { Card, Problem, Table, useLoad, when } from './ui'

export function Jobs() {
  const { data, error, again } = useLoad(() => get<{ jobs: Job[] }>('/admin-api/jobs'), 'jobs')
  return (
    <>
      <div className="row spread">
        <h1>Jobs</h1>
        <button onClick={again}>Refresh</button>
      </div>
      <Problem message={error} />
      <Card title="Background work, newest first">
        <Table head={['Started', 'Firm', 'Kind', 'State', 'Progress', 'Error', 'Finished']} empty={!!data && !data.jobs.length}>
          {data?.jobs.map((j) => (
            <tr key={j.id}>
              <td>{when(j.created_at)}</td>
              <td>{j.firm_name}</td>
              <td>{j.kind}</td>
              <td>
                <span className={j.status === 'FAILED' ? 'tag bad' : 'tag'}>{j.status}</span>
              </td>
              <td>{j.progress}%</td>
              <td>{j.error_code || '—'}</td>
              <td>{when(j.finished_at)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  )
}
