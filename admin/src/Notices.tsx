import { useState } from 'react'
import { get, post, type Firm } from './api'
import { DataTable } from './table'
import { Form, Page, Problem, Tag, useLoad, useRun } from './ui'
import { day } from './words'

interface Notice {
  id: string
  message: string
  firm_name: string | null
  at: string
  until: string
  live: boolean
}

export function Notices() {
  const { data, error, again } = useLoad(() => get<{ notices: Notice[] }>('/admin-api/notices'), 'notices')
  const firms = useLoad(() => get<{ firms: Firm[] }>('/admin-api/firms'), 'notice-firms')
  const { problem, run } = useRun(again)
  const [adding, setAdding] = useState(false)
  return (
    <Page title="Announcements" about="A line at the top of every page in the firm app." side={<button className="primary" onClick={() => setAdding(true)}>New announcement</button>}>
      <Problem message={problem || error} />
      {adding && (
        <Form
          title="New announcement"
          submit="Show it"
          onCancel={() => setAdding(false)}
          fields={[
            { name: 'message', label: 'Message', wide: true, required: true },
            { name: 'firm_id', label: 'Who sees it', options: [['', 'Every firm'], ...(firms.data?.firms ?? []).map((f) => [f.id, f.name] as const)] },
            { name: 'until', label: 'Last day', type: 'date', required: true },
          ]}
          onSubmit={async (v) => {
            if (await run(() => post('/admin-api/notices', v))) setAdding(false)
          }}
        />
      )}
      <DataTable
        name="Announcements"
        rows={data?.notices ?? null}
        rowKey={(n) => n.id}
        empty="Nothing has been announced."
        columns={[
          { key: 'message', label: 'Message', value: (n) => n.message, cell: (n) => n.message },
          { key: 'firm', label: 'Who sees it', value: (n) => n.firm_name ?? 'Every firm', cell: (n) => n.firm_name ?? 'Every firm' },
          { key: 'at', label: 'From', value: (n) => n.at, cell: (n) => <span className="date">{day(n.at)}</span> },
          { key: 'until', label: 'Last day', value: (n) => n.until, cell: (n) => <span className="date">{day(n.until)}</span> },
          { key: 'live', label: 'State', value: (n) => (n.live ? 'Showing' : 'Ended'), cell: (n) => <Tag tone={n.live ? 'good' : 'plain'}>{n.live ? 'Showing' : 'Ended'}</Tag> },
          { key: 'do', label: '', kind: 'action', cell: (n) => n.live && <button onClick={() => void run(() => post(`/admin-api/notices/${n.id}/end`))}>Stop showing</button> },
        ]}
      />
    </Page>
  )
}
