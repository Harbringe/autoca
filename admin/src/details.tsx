// What came along with a ticket, laid out for finding the fault.
import { useState } from 'react'
import { DataTable } from './table'
import { Facts, Panel } from './ui'
import { when } from './words'

interface Refused {
  at?: string
  method?: string
  path?: string
  status?: string
  code?: string
  id?: string
}
interface Failed {
  at: string
  kind: string
  code?: string
  id: string
  /** "page 14": where in the file it stopped, when it said so. */
  place?: string
  file?: string
  seconds?: number
}
/** What the reader's own codes mean (core/jobs.py). */
const MEANS: Record<string, string> = {
  unreadable_file: 'The file is damaged, or is not what its name says. Ask them to download it again.',
  pages_missing: 'The file was cut short. Ask them to download it again.',
  password_required: 'The file is locked and no password was given.',
  password_incorrect: 'The password they gave is wrong.',
  no_text_layer: 'It is a scan or a photo, with no text to read.',
  scan_service_unavailable: 'Our scan reader was not available. This one is ours.',
  unsupported_bank: 'We could not tell which bank it is from.',
  balance_chain_broken: 'The running balance does not add up: a row was missed or misread.',
  statement_rows_repeated_or_missing: 'The file prints some transactions twice or leaves some out, usually because several statements were joined into one.',
  columns_not_inferred: 'We could not tell which column is which.',
  statement_unreadable: 'We could not read the table in it.',
  statement_period_missing: 'There is a gap before this statement. An earlier one is missing.',
  statement_elsewhere: 'The same statement is already with another client or account.',
  statement_overlaps_tally_import: 'Entries from Tally already cover these dates.',
  bad_amount: 'An amount in it could not be read.',
  reader_stopped: 'Our reader stopped part way. This one is ours.',
  internal_error: 'A fault of ours. Look it up in the server log by the job id.',
}
const KINDS: Record<string, string> = { 'statement.ingest': 'Bank statement' }
function meant(status = '', code = ''): string {
  if (code === 'not_json' || ['502', '503', '504'].includes(status)) return 'The server could not be reached, as when it restarts'
  if (status.startsWith('5')) return 'A fault of ours: look up the request id in the server log'
  return ({ '400': 'Something sent was not valid', '403': 'Their role does not allow it', '404': 'It is not there', '409': 'Not possible in the present state', '413': 'The file was too large', '422': 'A rule refused it', '429': 'Too many in a short time' } as Record<string, string>)[status] ?? ''
}
export interface Details {
  steps?: string
  expected?: string
  often?: string
  where?: string
  page?: string
  browser?: string
  screen?: string
  window?: string
  language?: string
  timezone?: string
  build?: string
  trail?: string[]
  crashes?: string[]
  failures?: Refused[]
  found?: { role?: string; account?: string; refused?: Refused[]; jobs?: Failed[] }
}

/** "Chrome 143 on Windows", from what a browser calls itself. The whole of it is shown when it is none of these. */
export function browserOf(agent: string): string {
  const name = ([['Edg/', 'Edge'], ['OPR/', 'Opera'], ['Firefox/', 'Firefox'], ['Chrome/', 'Chrome'], ['Version/', 'Safari']] as const).find(([mark]) => agent.includes(mark))
  if (!name) return agent
  const on = ([['Android', 'Android'], ['iPhone', 'iPhone'], ['iPad', 'iPad'], ['Windows', 'Windows'], ['Mac OS', 'Mac'], ['Linux', 'Linux']] as const).find(([mark]) => agent.includes(mark))
  return `${name[1]} ${agent.split(name[0])[1]?.split('.')[0]}${on ? ` on ${on[1]}` : ''}`
}

/** What the browser saw refused and what the server refused, each once, newest first. */
export function refusals(d: Details): Refused[] {
  const all = new Map<string, Refused>()
  for (const r of [...(d.found?.refused ?? []), ...(d.failures ?? [])]) {
    const key = r.id || `${r.at}${r.path}`
    all.set(key, { ...all.get(key), ...r })
  }
  return [...all.values()].sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))
}
export const faults = (d: Details) => refusals(d).length + (d.crashes?.length ?? 0) + (d.found?.jobs?.length ?? 0)

export function DetailsPanel({ number, details: d }: { number: number; details: Details }) {
  const [copied, setCopied] = useState(false)
  const failed = refusals(d)
  const jobs = d.found?.jobs ?? []
  const told = ([['What they were doing', d.steps], ['What should have happened', d.expected], ['How often', d.often], ['Client, file or entry', d.where]] as const).filter(([, v]) => v)
  const around = ([
    ['Page they were on', d.page], ['Pages before that', d.trail?.join('\n')], ['Errors on the page', d.crashes?.join('\n')],
    ['Role', d.found?.role], ['Firm account', d.found?.account === 'read_only' ? 'Read only' : d.found?.account === 'open' ? 'Open' : d.found?.account],
    ['Browser', d.browser && browserOf(d.browser)], ['Screen', d.screen], ['Window', d.window],
    ['Language, time zone', [d.language, d.timezone].filter(Boolean).join(', ')], ['App version', d.build],
  ] as const).filter(([, v]) => v)
  if (!told.length && !around.length) return <Panel title="Details"><p className="muted">This ticket came without details.</p></Panel>
  const rows = (list: readonly (readonly [string, string | undefined])[]) => list.map(([k, v]) => [k, <span key={k} className="lines">{v}</span>] as [string, React.ReactNode])
  const copy = () => void navigator.clipboard.writeText(`Ticket #${number}\n${JSON.stringify(d, null, 2)}`).then(() => setCopied(true))
  return (
    <div className="section">
      {told.length > 0 && <Panel title="What they told us"><Facts rows={rows(told)} /></Panel>}
      <Panel title="Where it happened" side={<button onClick={copy}>{copied ? 'Copied' : 'Copy all details'}</button>}><Facts rows={rows(around)} /></Panel>
      {jobs.length > 0 && (
        <Panel title="Their uploads that failed that day">
          <Facts
            rows={jobs.map((j) => [
              when(j.at),
              <div key={j.id} className="lines">
                <b>{KINDS[j.kind] ?? j.kind}{j.file && ` (${j.file.toUpperCase()})`}{j.place && `, stopped at ${j.place}`}</b>
                <div>{MEANS[j.code ?? ''] ?? ''}</div>
                <div className="cell-sub">{[j.code || 'no code', j.seconds !== undefined && `after ${j.seconds} s`, `job id ${j.id}`].filter(Boolean).join(', ')}</div>
              </div>,
            ])}
          />
        </Panel>
      )}
      <Panel title="Requests that failed before they asked">
        <DataTable<Refused>
          name={`Ticket ${number} failed requests`}
          download={false}
          rows={failed}
          rowKey={(r) => r.id || `${r.at}${r.path}`}
          empty="None. Nothing they did was refused by the server."
          columns={[
            { key: 'at', label: 'When', value: (r) => r.at ?? '', cell: (r) => <span className="date">{r.at ? when(r.at) : ''}</span> },
            { key: 'what', label: 'Request', value: (r) => `${r.method} ${r.path}`, cell: (r) => <div className="lines">{r.method} {r.path}<div className="cell-sub">Request id {r.id || 'not known'}</div></div> },
            { key: 'status', label: 'Answer', value: (r) => `${r.status} ${r.code ?? ''}`, cell: (r) => <div className="lines">{meant(r.status, r.code) || 'Refused'}<div className="cell-sub">{r.status} {r.code}</div></div> },
          ]}
        />
      </Panel>
    </div>
  )
}
