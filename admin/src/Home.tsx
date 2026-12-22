import { useState } from 'react'
import { get, post } from './api'
import { CostTrend, Credits, IncomeTrend, WhereItWent, type Overview } from './costing'
import { monthName } from './money'
import { DataTable } from './table'
import { Figures, Form, Page, Problem, Section, Tag, useLoad, useRun } from './ui'
import { count, thisMonth } from './usage'
import { dollars, rupees } from './words'

export interface Alert {
  key: string
  tone: 'bad' | 'warn'
  title: string
  detail: string
  firm_id: string | null
  firm_name: string | null
  go: string
}
interface Income {
  recurring_paise: number
  from_month: string
  paying: number
  trials: number
  no_plan: number
  trials_ended: number
  trials_kept: number
  lost: number
}

export function Home({ go }: { go: (path: string) => void }) {
  const costs = useLoad(() => get<Overview>(`/admin-api/costs?month=${thisMonth()}`), 'home-costs')
  const income = useLoad(() => get<Income>('/admin-api/income'), 'home-income')
  const alerts = useLoad(() => get<{ alerts: Alert[] }>('/admin-api/alerts'), 'home-alerts')
  const { problem, run } = useRun(alerts.again)
  const [closing, setClosing] = useState<Alert | null>(null)
  const i = income.data
  const c = costs.data

  return (
    <Page title="Home" about="What needs you, what comes in and what goes out." side={<button onClick={() => { costs.again(); income.again(); alerts.again() }}>Refresh</button>}>
      <Problem message={problem || alerts.error || income.error || costs.error} />
      <Figures
        items={[
          ['Monthly income', i ? rupees(i.recurring_paise) : '…', i ? `from ${count(i.paying)} on a plan, by ${monthName(`${i.from_month}-01`)} work` : ''],
          ['Cost this month', c ? rupees(c.total.gross_paise) : '…', c ? `${dollars(c.total.gross_cents)} so far. You pay ${rupees(c.total.net_paise)}` : ''],
          ['On trial', i ? count(i.trials) : '…', i ? (i.trials_ended ? `${count(i.trials_kept)} of ${count(i.trials_ended)} ended trials stayed` : 'no trial has ended yet') : ''],
          ['No plan', i ? count(i.no_plan) : '…', 'in service, not charged'],
          ['Firms lost', i ? count(i.lost) : '…', 'disabled in the last year'],
        ]}
      />
      <Credits />
      <Section title="Needs you">
        {closing && (
          <Form key={closing.key} title={`Put away: ${closing.title}${closing.firm_name ? `, ${closing.firm_name}` : ''}`} about="It comes back only if it happens again." reason submit="Put away" onCancel={() => setClosing(null)}
            onSubmit={async (v) => { if (await run(() => post('/admin-api/alerts', { key: closing.key, reason: v.reason }))) setClosing(null) }} />
        )}
        <DataTable
          name="Needs you"
          download={false}
          rows={alerts.data?.alerts ?? null}
          rowKey={(a) => a.key}
          empty="Nothing needs you right now."
          columns={[
            { key: 'title', label: 'What', value: (a) => a.title, cell: (a) => <><Tag tone={a.tone}>{a.title}</Tag><div className="cell-sub">{a.detail}</div></> },
            { key: 'firm', label: 'Firm', value: (a) => a.firm_name, cell: (a) => a.firm_name ?? '—' },
            { key: 'do', label: '', kind: 'action', cell: (a) => <><button onClick={() => go(a.go)}>Open</button>{' '}<button className="quiet" onClick={() => setClosing(a)}>Put away</button></> },
          ]}
        />
      </Section>
      {c && (
        <>
          <div className="halves">
            <IncomeTrend trend={c.trend} />
            <WhereItWent title="Where this month’s money went" total={c.total} categories={c.categories} />
          </div>
          <CostTrend trend={c.trend} categories={c.categories} />
        </>
      )}
    </Page>
  )
}
