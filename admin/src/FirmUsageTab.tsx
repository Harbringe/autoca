import { useState } from 'react'
import { get } from './api'
import { Card, Problem, Table, useLoad } from './ui'
import { COLUMNS, count, dollars, Figures, MonthPicker, size, thisMonth, time, type ClientUsage } from './usage'

export function FirmUsageTab({ id }: { id: string }) {
  const [month, setMonth] = useState(thisMonth)
  const { data, error } = useLoad(() => get<{ clients: ClientUsage[] }>(`/admin-api/firms/${id}/usage?month=${month}`), `${id}:${month}`)
  const clients = data?.clients ?? []
  const sum = (key: keyof ClientUsage) => clients.reduce((total, c) => total + (c[key] as number), 0)

  return (
    <>
      <div className="row spread">
        <MonthPicker month={month} onChange={setMonth} />
      </div>
      <Problem message={error} />
      <Figures
        items={[
          ['Billable clients', count(clients.filter((c) => c.billable).length), `of ${clients.filter((c) => !c.client_id.startsWith('00000000')).length}`],
          ['AI cost', dollars(sum('ai_cost_micro_usd')), `${count(sum('ai_calls'))} calls, ${count(sum('ai_failed'))} failed`],
          ['Files stored', size(sum('storage_bytes')), 'as of now'],
          ['Processing', time(sum('cpu_ms') + sum('job_cpu_ms')), 'web and background CPU'],
          ['Changes made', count(sum('uploads') + sum('edits') + sum('deletes')), `${count(sum('uploads'))} uploads`],
        ]}
      />
      <Card title="By client">
        <Table head={['Client', 'Billable', ...COLUMNS.map((c) => c.label)]} empty={!!data && !clients.length}>
          {clients.map((c) => (
            <tr key={c.client_id}>
              <td>{c.name}</td>
              <td>{c.billable ? <span className="tag">Yes</span> : <span className="muted">Free</span>}</td>
              {COLUMNS.map((column) => (
                <td key={column.key} className="num">
                  {column.show(c[column.key as keyof ClientUsage] as number)}
                </td>
              ))}
            </tr>
          ))}
        </Table>
        <p className="muted">A client is billable if anything was uploaded, changed or deleted for it in the month. Looking and exporting do not count.</p>
      </Card>
    </>
  )
}
