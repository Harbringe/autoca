import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { get, post } from './api'
import { DetailsPanel, faults, type Details } from './details'
import { PRIORITIES, STATES, TOPICS, Waited, type Holder, type Ticket } from './desk'
import { Picked, SentFiles, type SentFile } from './files'
import { byItself, useLive } from './live'
import { Facts, Page, Panel, Problem, Tabs, Tag, useLoad, useRun } from './ui'
import { when } from './words'

interface Entry {
  id: number
  at: string
  kind: 'reply' | 'state' | 'note' | 'change'
  from_firm: boolean
  who: string
  text: string
  files: SentFile[]
}
interface Detail {
  ticket: Ticket
  people: Holder[]
  details: Details
  entries: Entry[]
}
const options = (words: Record<string, readonly [string, ...unknown[]] | string>) =>
  Object.entries(words).map(([value, w]) => (
    <option key={value} value={value}>
      {typeof w === 'string' ? w : w[0]}
    </option>
  ))

function Line({ e, number, read }: { e: Entry; number: number; read: string | null }) {
  if (e.kind === 'state' || e.kind === 'change')
    return (
      <li className="event">
        {e.who}: {e.text}
        <span>{when(e.at)}</span>
      </li>
    )
  return (
    <li className={`said ${e.kind === 'note' ? 'note' : e.from_firm ? 'firm' : 'us'}`}>
      <div className="row">
        <b>{e.who}</b>
        {e.kind === 'note' ? <Tag tone="warn">Private note</Tag> : e.from_firm ? null : <Tag tone="good">Support</Tag>}
        <span className="muted small">{when(e.at)}</span>
      </div>
      {e.text && <p>{e.text}</p>}
      <SentFiles number={number} files={e.files} />
      {read && <span className="muted small">Read {when(read)}</span>}
    </li>
  )
}

type Which = 'note' | 'reply'
type Drafts = Record<Which, { text: string; files: File[] }>
const EMPTY = { text: '', files: [] }

function Write({ number, firm, takes, run, drafts, setDrafts, note, setNote }: { number: number; firm: string; takes: boolean; run: (work: () => Promise<unknown>) => Promise<boolean>; drafts: Drafts; setDrafts: (change: (d: Drafts) => Drafts) => void; note: boolean; setNote: (note: boolean) => void }) {
  const which = note ? 'note' : 'reply'
  const { text, files } = drafts[which]
  const edit = (change: Partial<Drafts[Which]>) => setDrafts((d) => ({ ...d, [which]: { ...d[which], ...change } }))
  const [busy, setBusy] = useState(false)
  const off = busy || (!text.trim() && !files.length)
  async function send(body: Record<string, string | boolean>) {
    if (off) return
    setBusy(true)
    let what: unknown = { text, ...body }
    if (files.length) {
      const form = new FormData()
      for (const [k, v] of Object.entries({ text, ...body })) form.set(k, String(v))
      for (const f of files) form.append('files', f)
      what = form
    }
    if (await run(() => post(`/admin-api/support/tickets/${number}/reply`, what))) setDrafts((d) => ({ ...d, [which]: EMPTY }))
    setBusy(false)
  }
  const main = () => void send(note ? { note: true } : { then: 'waiting' })
  const add = (more: File[]) => edit({ files: [...files, ...more].slice(0, 5) })
  return (
    <form
      className={note ? 'write note' : 'write'}
      onSubmit={(e) => e.preventDefault()}
      onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); add([...e.clipboardData.files]) } }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); add([...e.dataTransfer.files]) }}
    >
      <div className="pick" role="group" aria-label="Write">
        <button type="button" aria-pressed={!note} onClick={() => setNote(false)}>Reply to the firm</button>
        <button type="button" aria-pressed={note} onClick={() => setNote(true)}>Private note</button>
      </div>
      <label>
        {note ? 'Only the support desk sees this' : `${firm} will read this${takes ? '. Answering makes the ticket yours' : ''}`}
        <textarea
          rows={3}
          value={text}
          readOnly={busy}
          onChange={(e) => edit({ text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing || !window.matchMedia?.('(pointer: fine)').matches) return
            e.preventDefault()
            main()
          }}
        />
      </label>
      <Picked files={files} change={(f) => edit({ files: f })} />
      <div className="row">
        {note ? (
          <button className="primary" disabled={off} onClick={main}>Save note</button>
        ) : (
          <>
            <button className="primary" disabled={off} onClick={main}>Send reply</button>
            <button disabled={off} onClick={() => void send({ then: 'resolved' })}>Send and resolve</button>
            <button className="quiet" disabled={off} title="We still owe them something" onClick={() => void send({ then: 'open' })}>Send, still ours to do</button>
          </>
        )}
        {busy && files.length > 0 && <span className="muted">Sending the files…</span>}
      </div>
    </form>
  )
}

export function TicketPage({ number, me, back, openFirm }: { number: number; me: string; back: () => void; openFirm?: (id: string) => void }) {
  const { data, error, again } = useLoad(() => get<Detail>(byItself(`/admin-api/support/tickets/${number}`)), `ticket${number}`)
  const { problem, run } = useRun(again)
  const [tab, setTab] = useState<'talk' | 'details'>('talk')
  const [note, setNote] = useState(false)
  // Two drafts, never one: a private note must not be sitting in the box when it turns into a reply to the firm.
  const [drafts, setDrafts] = useState<Drafts>({ note: EMPTY, reply: EMPTY })
  // A note being written is not told to the firm: only the reply's words count as writing.
  const live = useLive(number, again, note ? '' : drafts.reply.text)
  useEffect(() => {
    if (!live.news) return
    const was = document.title
    document.title = `New message, #${number}`
    return () => { document.title = was }
  }, [live.news, number])
  const story = useRef<HTMLOListElement>(null)
  const atEnd = useRef(true)
  const count = data?.entries.length
  useLayoutEffect(() => {
    if (atEnd.current && story.current) story.current.scrollTop = story.current.scrollHeight
  }, [count, tab])
  if (!data) return error ? <Problem message={error} /> : <p className="muted">Opening the ticket…</p>
  const { ticket: t, entries, people, details } = data
  const change = (body: Record<string, unknown>) => void run(() => post(`/admin-api/support/tickets/${number}/change`, body))
  const gone = t.assigned_to && !people.some((p) => p.id === t.assigned_to)
  const last = entries.filter((e) => e.kind === 'reply' && !e.from_firm).at(-1)
  const found = faults(details)
  return (
    <Page
      title={<>{t.subject} <Tag tone={STATES[t.state][1]}>{STATES[t.state][0]}</Tag></>}
      about={<button className="link" onClick={back}>All tickets</button>}
      side={
        <>
          {t.assigned_to !== me && t.state !== 'resolved' && <button onClick={() => change({ assigned_to: me })}>Take it</button>}
          <button onClick={() => change({ state: t.state === 'resolved' ? 'open' : 'resolved' })}>{t.state === 'resolved' ? 'Reopen' : 'Resolve'}</button>
        </>
      }
    >
      <Problem message={problem || error} />
      <div className="ticket">
        <div className="section">
          <Tabs tabs={[['talk', 'Conversation'], ['details', found ? `Details (${found} ${found === 1 ? 'failure' : 'failures'} found)` : 'Details']]} at={tab} go={setTab} />
          {tab === 'details' ? <DetailsPanel number={number} details={details} /> : (
            <>
              <ol ref={story} className="story" role="log" aria-label="Conversation" tabIndex={0} onScroll={(e) => { const box = e.currentTarget; atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80 }}>
                {entries.map((e) => <Line key={e.id} e={e} number={number} read={e === last && !!t.seen_at && t.seen_at >= e.at ? t.seen_at : null} />)}
              </ol>
              <p role="status" className="here">{live.here && (live.typing ? `${live.here} is writing…` : `${live.here} is here now`)}</p>
              <Write number={number} firm={t.firm_name} takes={!t.assigned_to} run={(work) => { atEnd.current = true; return run(work) }} drafts={drafts} setDrafts={setDrafts} note={note} setNote={setNote} />
            </>
          )}
        </div>
        <Panel title={`Ticket #${t.number}`}>
          <label>
            Assigned to
            <select value={t.assigned_to ?? ''} onChange={(e) => change({ assigned_to: e.target.value })}>
              <option value="">Nobody</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.name}{p.id === me ? ' (you)' : ''}</option>)}
              {gone && <option value={t.assigned_to!}>{t.assigned_name}</option>}
            </select>
          </label>
          <label>
            Priority
            <select value={t.priority} onChange={(e) => change({ priority: e.target.value })}>{options(PRIORITIES)}</select>
          </label>
          <label>
            Status
            <select value={t.state} onChange={(e) => change({ state: e.target.value })}>{options(STATES)}</select>
          </label>
          <label>
            About
            <select value={t.topic} onChange={(e) => change({ topic: e.target.value })}>{options(TOPICS)}</select>
          </label>
          <Facts
            rows={[
              ['Firm', openFirm ? <button className="link" onClick={() => openFirm(t.firm_id)}>{t.firm_name}</button> : t.firm_name],
              ['Asked by', <>{t.from_name}{t.from_name !== t.from_email && <div className="cell-sub">{t.from_email}</div>}</>],
              ['Asked', when(t.created_at)],
              ['First reply', t.first_reply_at ? when(t.first_reply_at) : 'Not yet'],
              ['Waiting for us', <Waited t={t} />],
              ...(t.resolved_at ? [['Resolved', when(t.resolved_at)] as [string, string]] : []),
            ]}
          />
        </Panel>
      </div>
    </Page>
  )
}
