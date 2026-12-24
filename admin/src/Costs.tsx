import { useState } from 'react'
import { get, post, type Firm } from './api'
import { Ranks } from './charts'
import { categoryColumns, CostTrend, Credits, Guess, IncomeTrend, lineColumns, partsOf, WhereItWent, type Category, type Line, type Overview } from './costing'
import { money, monthName } from './money'
import { DataTable } from './table'
import { Figures, Form, Page, Panel, Problem, Section, Tabs, Tag, useLoad, useRun } from './ui'
import { count, DailyChart, MonthPicker, thisMonth } from './usage'
import { day, dollars, plain, rupees, when } from './words'

const TABS = [['overview', 'Overview'], ['firms', 'By firm'], ['lines', 'Line by line'], ['ai', 'AI'], ['bills', 'Bills entered']] as const
type FirmRow = Overview['firms'][number]
type Work = Overview['ai']['work'][number]
const WORK: Record<string, string> = { CLASSIFY: 'Sorting bank entries', SCAN: 'Reading files', OTHER: 'Other' }

export function Costs({ openFirm }: { openFirm: (id: string) => void }) {
  const [month, setMonth] = useState(thisMonth)
  const [tab, setTab] = useState<(typeof TABS)[number][0]>('overview')
  const [adding, setAdding] = useState(false)
  const [asking, setAsking] = useState(false)
  const [said, setSaid] = useState('')
  const [turn, setTurn] = useState(0)
  const { data, error, again } = useLoad(() => get<Overview>(`/admin-api/costs?month=${month}`), `costs${month}`)
  const { problem, run } = useRun(() => {
    again()
    setTurn((n) => n + 1)
  })

  async function readAws(rate: string) {
    setSaid('')
    const ok = await run(async () => {
      const done = await post<{ open: boolean; added: number }>('/admin-api/costs/aws', { month, rate })
      setSaid(done.open ? 'AWS figures so far this month are in. They become final when AWS closes the month.' : done.added ? `The AWS bill is in: ${done.added} lines added.` : 'Nothing has changed on the AWS bill.')
    })
    if (ok) setAsking(false)
  }

  const partly = !!data?.since && data.since.slice(0, 7) === month && !data.since.endsWith('-01')
  return (
    <Page
      title="Costs"
      about="Every bill, and which firm it was spent on. The parts always add up to the bill."
      side={
        <>
          <MonthPicker month={month} onChange={(m) => { setMonth(m); setSaid('') }} />
          <button onClick={() => setAsking(true)}>Read AWS bill</button>
          <button className="primary" onClick={() => setAdding(true)}>Add a bill</button>
        </>
      }
    >
      <Problem message={problem || error} />
      {said && <p role="status" className="muted">{said}</p>}
      {asking && (
        <Form key={month} title={`Read the AWS bill for ${monthName(`${month}-01`)}`} submit="Read it" onCancel={() => setAsking(false)} onSubmit={(v) => readAws(v.rate ?? '')}
          about={`AWS charges about one US cent for this. AWS bills in dollars: give the rate your bank used, or leave it empty for ${data ? `₹${Number(data.rate)}` : 'the usual rate'}. You can read the bill again with the right rate later.`}
          fields={[{ name: 'rate', label: 'Rupees to a dollar', type: 'money' }]} />
      )}
      {adding && <AddBill month={month} onCancel={() => setAdding(false)} send={async (v) => { if (await run(() => post('/admin-api/costs/bills', v))) { setAdding(false); setSaid('Bill added.') } }} />}
      {data?.aws === 'none' && <p className="told">The AWS bill for this month is not in yet, so server, storage and network costs are missing. Select Read AWS bill.</p>}
      {partly && <p className="told">Use was measured from {day(data.since)}, so bills for this month are divided by what was used after that.</p>}
      {data && (
        <Figures
          items={[
            ['Cost', rupees(data.total.gross_paise), `${dollars(data.total.gross_cents)} ${data.open ? 'so far this month' : 'before credits'}`],
            ['Covered by credits', rupees(data.total.credit_paise), `${dollars(data.total.credit_cents)} you would otherwise pay`],
            ['You pay', rupees(data.total.net_paise), `${dollars(data.total.net_cents)} after credits`],
            ['Invoiced', rupees(data.invoiced_paise), 'for the month, before tax'],
            ['Invoiced less cost', rupees(data.invoiced_paise - data.total.gross_paise), 'as if there were no credits'],
          ]}
        />
      )}
      <Credits turn={turn} />
      <Tabs tabs={TABS} at={tab} go={setTab} />
      {!data && !error && <p className="muted">Adding it up…</p>}

      {data && tab === 'overview' && (
        <>
          <div className="halves">
            <WhereItWent total={data.total} categories={data.categories} />
            <Panel title="Who it was spent on">
              {data.firms.some((f) => f.gross_paise > 0) ? <Ranks rows={data.firms.map((f) => ({ key: f.firm_id, name: f.name, parts: partsOf(f, data.categories), open: () => openFirm(`${f.firm_id}/costs`) }))} /> : <p className="muted">Nothing could be divided between firms this month.</p>}
              <Adds data={data} />
            </Panel>
          </div>
          <div className="halves">
            <CostTrend trend={data.trend} categories={data.categories} />
            <IncomeTrend trend={data.trend} />
          </div>
        </>
      )}

      {data && tab === 'firms' && (
        <DataTable
          name={`Cost by firm ${month}`}
          rows={[...data.firms, ...(data.unsplit.gross_paise || data.unsplit.credit_paise ? [{ ...data.unsplit, firm_id: '', name: 'Not divided', invoiced_paise: 0 }] : [])]}
          rowKey={(f) => f.firm_id}
          start={{ key: 'gross', down: true }}
          empty="No firms yet."
          columns={[
            { key: 'name', label: 'Firm', value: (f) => f.name, cell: (f) => (f.firm_id ? <button className="link" onClick={() => openFirm(`${f.firm_id}/costs`)}>{f.name}</button> : <span className="muted">{f.name}</span>) },
            ...categoryColumns<FirmRow>(data.categories.filter((c) => data.total.by[c.key])),
            money<FirmRow>('gross', 'Cost', (f) => f.gross_paise, (f) => f.gross_cents),
            money<FirmRow>('credit', 'Credits', (f) => f.credit_paise, (f) => f.credit_cents),
            money<FirmRow>('invoiced', 'Invoiced', (f) => f.invoiced_paise),
            money<FirmRow>('margin', 'Invoiced less cost', (f) => f.invoiced_paise - f.gross_paise),
          ]}
          note={<Adds data={data} />}
        />
      )}

      {data && tab === 'lines' && (
        <DataTable
          name={`Cost lines ${month}`}
          search="Search lines"
          rows={data.lines}
          rowKey={(r) => r.id}
          start={{ key: 'gross', down: true }}
          empty="No costs recorded for this month."
          columns={[
            ...lineColumns(data.categories),
            money<Line>('credit', 'Credits', (r) => r.credit_paise),
            money<Line>('net', 'You pay', (r) => r.net_paise),
            { key: 'split', label: 'Divided by', value: (r) => r.split, cell: (r) => r.split },
            { ...money<Line>('unsplit', 'Not divided', (r) => r.unsplit_paise), cell: (r) => (r.unsplit_paise ? <>{rupees(r.unsplit_paise)}<div className="cell-sub">{r.why}</div></> : '—') },
          ]}
          note={`Billed is the provider’s final figure. So far is the provider’s figure for a month still open${data.aws_taken_at ? `, read ${when(data.aws_taken_at)}` : ''}. Estimated is worked out from list prices at ₹${Number(data.rate)} to the dollar.`}
        />
      )}

      {data && tab === 'ai' && (
        <>
          {data.ai.billed_paise !== null && (
            <p className="sum">
              The AI bill is <b>{rupees(data.ai.billed_paise)}</b> and the calls counted here come to <b>{rupees(data.ai.recorded_paise ?? 0)}</b>, a difference of <b>{rupees(data.ai.billed_paise - (data.ai.recorded_paise ?? 0))}</b>. The bill is what is used.
            </p>
          )}
          <Panel title="AI cost each day">
            <DailyChart month={month} days={data.ai.days} pick={(d) => d.cost_paise} show={rupees} label="AI cost" />
          </Panel>
          <Section title="What the calls were for">
            <DataTable
              name={`AI cost ${month}`}
              rows={data.ai.work}
              rowKey={(r) => `${r.purpose}${r.model}`}
              start={{ key: 'cost', down: true }}
              empty="No AI calls this month."
              columns={[
                { key: 'work', label: 'Work', value: (r) => WORK[r.purpose] ?? plain(r.purpose), cell: (r) => WORK[r.purpose] ?? plain(r.purpose) },
                { key: 'model', label: 'Model', value: (r) => r.model, cell: (r) => r.model || '—' },
                ...([['calls', 'Calls'], ['failed', 'Failed'], ['unpriced', 'No price known'], ['tokens_in', 'Tokens in'], ['tokens_out', 'Tokens out']] as const).map(([key, label]) => ({ key, label, kind: 'number' as const, value: (r: Work) => r[key], cell: (r: Work) => count(r[key]), total: (all: Work[]) => count(all.reduce((n, r) => n + r[key], 0)) })),
                money<Work>('cost', 'Cost', (r) => r.cost_paise, (r) => r.cost_paise / Number(data.rate)),
              ]}
              note="From list prices. A failed call, or one with no known price, shows as ₹0.00 here, but the provider may still charge for it."
            />
          </Section>
        </>
      )}

      {tab === 'bills' && <Bills turn={turn} categories={data?.categories ?? []} reverse={(id, reason) => run(() => post(`/admin-api/costs/bills/${id}/reverse`, { reason }))} />}
    </Page>
  )
}

const Adds = ({ data }: { data: Overview }) => (
  <p className="sum">
    <b>{rupees(data.total.gross_paise - data.unsplit.gross_paise)}</b> for firms and <b>{rupees(data.unsplit.gross_paise)}</b> not divided make the whole <b>{rupees(data.total.gross_paise)}</b>.
  </p>
)

interface Kept {
  id: string
  source: string
  vendor: string
  service: string
  category: string
  split: string
  start: string
  end: string
  original: string
  rate: string
  paid_on: string | null
  gross_paise: number
  credit_paise: number
  net_paise: number
  reference: string
  state: 'kept' | 'reversed' | 'reversal'
}
interface Books {
  bills: Kept[]
  rules: Record<string, string>
  categories: (Category & { split: string })[]
  vendors: string[]
  models: string[]
}

function Bills({ turn, categories, reverse }: { turn: number; categories: Category[]; reverse: (id: string, reason: string) => Promise<boolean> }) {
  const { data, error } = useLoad(() => get<Books>('/admin-api/costs/bills'), `bills${turn}`)
  const [undoing, setUndoing] = useState<Kept | null>(null)
  const name = (key: string) => categories.find((c) => c.key === key)?.name ?? key
  return (
    <>
      <Problem message={error} />
      {undoing && <Form key={undoing.id} title={`Reverse ${undoing.vendor}, ${rupees(undoing.net_paise)}`} about="The line stays and an equal one takes it away. Add the bill again if it was entered wrongly." reason danger submit="Reverse bill" onCancel={() => setUndoing(null)} onSubmit={async (v) => { if (await reverse(undoing.id, v.reason!)) setUndoing(null) }} />}
      <DataTable
        name="Bills entered"
        search="Search bills"
        rows={data?.bills ?? null}
        rowKey={(r) => r.id}
        empty="No bills yet. Read the AWS bill, or add one by hand."
        columns={[
          { key: 'vendor', label: 'From', value: (r) => `${r.vendor} ${r.service}`.trim(), cell: (r) => <>{r.vendor}<div className="cell-sub">{r.service}</div></> },
          { key: 'period', label: 'For', value: (r) => r.start, cell: (r) => <span className="date">{r.start.slice(0, 7) === r.end.slice(0, 7) ? monthName(r.start) : `${day(r.start)} to ${day(r.end)}`}</span> },
          { key: 'category', label: 'Type', value: (r) => name(r.category), cell: (r) => <span className="date">{name(r.category)}</span> },
          { key: 'split', label: 'Divided by', value: (r) => r.split, cell: (r) => r.split },
          { key: 'paid', label: 'Paid', value: (r) => r.paid_on, cell: (r) => <span className="date">{day(r.paid_on)}</span> },
          { key: 'reference', label: 'Reference', value: (r) => r.reference, cell: (r) => r.reference || '—' },
          { key: 'original', label: 'On the bill', kind: 'number', cell: (r) => <>{r.original}<Guess rate={r.rate} /></> },
          money<Kept>('gross', 'Cost', (r) => r.gross_paise),
          money<Kept>('credit', 'Credits', (r) => r.credit_paise),
          money<Kept>('net', 'You pay', (r) => r.net_paise),
          { key: 'do', label: '', kind: 'action', cell: (r) => (r.state !== 'kept' ? <Tag>{r.state === 'reversed' ? 'Reversed' : 'Reversal'}</Tag> : r.source === 'aws' ? <Tag>From AWS</Tag> : <button onClick={() => setUndoing(r)}>Reverse</button>) },
        ]}
      />
    </>
  )
}

function AddBill({ month, send, onCancel }: { month: string; send: (v: Record<string, string>) => Promise<void>; onCancel: () => void }) {
  const { data, error } = useLoad(() => get<Books>('/admin-api/costs/bills'), 'bill-form')
  const firms = useLoad(() => get<{ firms: Firm[] }>('/admin-api/firms'), 'bill-firms')
  const [year, number] = month.split('-').map(Number) as [number, number]
  if (!data || !firms.data) return <Problem message={error || firms.error} />
  return (
    <Form
      title="Add a bill"
      about="Enter it as the provider wrote it. For a dollar bill, add the rupees your bank took: that makes the cost exact. A bill for a year is spread over its days. For a prepaid account, enter what the month used, not the top-up."
      submit="Add bill"
      onCancel={onCancel}
      onSubmit={send}
      fields={[
        { name: 'vendor', label: 'From', required: true, suggest: data.vendors },
        { name: 'service', label: 'For what' },
        { name: 'category', label: 'Type', options: data.categories.map((c) => [c.key, c.name] as const) },
        { name: 'split', label: 'Divide it by', options: [['', 'The usual way for its type'], ...Object.entries(data.rules)] },
        { name: 'firm_id', label: 'If for one firm, which', options: [['', '—'], ...firms.data.firms.map((f) => [f.id, f.name] as const)] },
        { name: 'ai_models', label: 'For AI: models, or all', suggest: ['all', ...data.models] },
        { name: 'reference', label: 'Bill number' },
        { name: 'paid_on', label: 'Paid on', type: 'date', value: new Date().toLocaleDateString('en-CA'), required: true },
        { name: 'start', label: 'First day', type: 'date', value: `${month}-01`, required: true },
        { name: 'end', label: 'Last day', type: 'date', value: `${month}-${new Date(year, number, 0).getDate()}`, required: true },
        { name: 'currency', label: 'Currency', options: [['INR', 'Rupees'], ['USD', 'US dollars']] },
        { name: 'gross', label: 'Amount before credits', type: 'money', required: true },
        { name: 'credit', label: 'Credits', type: 'money' },
        { name: 'charged', label: 'Rupees your bank took (dollar bills)', type: 'money' },
      ]}
    />
  )
}
