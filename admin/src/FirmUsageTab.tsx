import { useState } from 'react'
import { get } from './api'
import { DataTable, type Column } from './table'
import { Figures, Problem, Section, Tag, useLoad } from './ui'
import { count, dollars, measureColumns, MonthPicker, size, thisMonth, time, type ClientUsage } from './usage'

const COLUMNS: Column<ClientUsage>[] = [
  { key: 'name', label: 'Client', value: (c) => c.name, cell: (c) => c.name },
  { key: 'billable', label: 'Billable', value: (c) => (c.billable ? 'Yes' : 'Free'), cell: (c) => <Tag tone={c.billable ? 'good' : 'plain'}>{c.billable ? 'Yes' : 'Free'}</Tag> },
  ...measureColumns<ClientUsage>(),
]

export function FirmUsageTab({ id }: { id: string }) {
  const [month, setMonth] = useState(thisMonth)
  const { data, error } = useLoad(() => get<{ clients: ClientUsage[] }>(`/admin-api/firms/${id}/usage?month=${month}`), `firm-usage${id}:${month}`)
  const clients = data?.clients ?? []
  const sum = (key: Exclude<keyof ClientUsage, 'client_id' | 'name' | 'billable'>) => clients.reduce((total, c) => total + c[key], 0)

  return (
    <>
      <Problem message={error} />
      {data && (
        <Figures
          items={[
            ['Billable clients', count(clients.filter((c) => c.billable).length), `of ${clients.filter((c) => !c.client_id.startsWith('00000000')).length}`],
            ['AI cost', dollars(sum('ai_cost_micro_usd')), `${count(sum('ai_calls'))} calls, ${count(sum('ai_failed'))} failed`],
            ['Files stored', size(sum('storage_bytes')), 'as of now'],
            ['Processing', time(sum('cpu_ms') + sum('job_cpu_ms')), 'web and background CPU'],
            ['Changes made', count(sum('uploads') + sum('edits') + sum('deletes')), `${count(sum('uploads'))} uploads`],
          ]}
        />
      )}
      <Section title="By client" side={<MonthPicker month={month} onChange={setMonth} />}>
        <DataTable name={`Client usage ${month}`} search="Search clients" columns={COLUMNS} rows={data?.clients ?? null} rowKey={(c) => c.client_id} start={{ key: 'ai_cost_micro_usd', down: true }} note="A client is billable if anything was uploaded, changed or deleted for it in the month. Looking and exporting do not count." />
      </Section>
    </>
  )
}
