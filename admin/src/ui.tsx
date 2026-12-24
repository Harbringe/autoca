import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from 'react'
import { keep, keepingAge, recall, tell } from './feedback'
import type { Tone } from './words'

export const Page = ({ title, about, side, children }: { title: ReactNode; about?: ReactNode; side?: ReactNode; children: ReactNode }) => (
  <>
    <header className="head-row">
      <div>
        <h1>{title}</h1>
        {about && <p>{about}</p>}
      </div>
      {side && <div className="row no-print">{side}</div>}
    </header>
    {children}
  </>
)

export const Section = ({ title, side, children }: { title: string; side?: ReactNode; children: ReactNode }) => (
  <section className="section">
    <div className="row">
      <h2>{title}</h2>
      {side}
    </div>
    {children}
  </section>
)

export const Panel = ({ title, side, children }: { title: string; side?: ReactNode; children: ReactNode }) => (
  <section className="panel">
    <div className="row" style={{ justifyContent: 'space-between' }}>
      <h2>{title}</h2>
      {side}
    </div>
    {children}
  </section>
)

export const Tag = ({ tone = 'plain', children }: { tone?: Tone; children: ReactNode }) => <span className={`tag ${tone}`}>{children}</span>

export const Facts = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="facts">
    {rows.flatMap(([name, value]) => [<dt key={name}>{name}</dt>, <dd key={`${name}:`}>{value}</dd>])}
  </dl>
)

export const Figures = ({ items }: { items: [string, ReactNode, ReactNode?][] }) => (
  <div className="figures">
    {items.map(([label, value, note]) => (
      <div key={label}>
        <span>{label}</span>
        <b>{value}</b>
        {note && <span>{note}</span>}
      </div>
    ))}
  </div>
)

export function Tabs<T extends string>({ tabs, at, go }: { tabs: readonly (readonly [T, string])[]; at: T; go: (tab: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([key, label]) => (
        <button key={key} role="tab" aria-selected={key === at} onClick={() => go(key)}>
          {label}
        </button>
      ))}
    </div>
  )
}

export const Problem = ({ message }: { message: string }) =>
  message ? (
    <p role="alert" className="problem">
      {message}
    </p>
  ) : null

/** A link that exists only on this screen: it is never stored, so closing the box loses it. */
export function OnceLink({ link, label, onClose }: { link: string; label: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="once" role="status">
      <b>{label}</b>
      <p className="muted">Copy it now and send it to them yourself. It is shown only once.</p>
      <code>{link}</code>
      <div className="row">
        <button className="primary" onClick={() => void navigator.clipboard.writeText(link).then(() => setCopied(true))}>
          {copied ? 'Copied' : 'Copy link'}
        </button>
        <button onClick={onClose}>Close</button>
      </div>
    </div>
  )
}

export interface FieldSpec {
  name: string
  label: string
  type?: 'text' | 'email' | 'number' | 'date' | 'month' | 'area' | 'money' | 'hidden'
  value?: string | number | null
  options?: readonly (readonly [string, string])[]
  required?: boolean
  max?: string
  /** Offered while typing; anything else can still be typed. */
  suggest?: string[]
  wide?: boolean
}

/** One form for every change here: named fields in, their words out. A change that alters access or money asks for its reason. */
export function Form({ title, about, fields, reason, submit, danger, onSubmit, onCancel, children }: { title?: string; about?: ReactNode; fields?: FieldSpec[]; reason?: boolean; submit: string; danger?: boolean; onSubmit: (values: Record<string, string>) => unknown; onCancel?: () => void; children?: ReactNode }) {
  const [why, setWhy] = useState('')
  const [busy, setBusy] = useState(false)
  const id = useId()
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || (reason && !why.trim())) return
    const values = Object.fromEntries([...new FormData(event.currentTarget)].map(([k, v]) => [k, String(v).trim()]))
    setBusy(true)
    try {
      await onSubmit(values)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className={title ? 'once' : 'section'} aria-label={title ?? submit} onSubmit={(e) => void send(e)}>
      {title && <b>{title}</b>}
      {about && <p className="muted">{about}</p>}
      <div className="fields">
        {fields?.map((f, i) =>
          f.type === 'hidden' ? (
            <input key={f.name} type="hidden" name={f.name} value={f.value ?? ''} />
          ) : (
            <label key={f.name} className={f.wide || f.type === 'area' ? 'wide' : undefined} htmlFor={`${id}${f.name}`}>
              {f.label}
              {f.options ? (
                <select id={`${id}${f.name}`} name={f.name} defaultValue={f.value ?? undefined} required={f.required}>
                  {f.options.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              ) : f.type === 'area' ? (
                <textarea id={`${id}${f.name}`} name={f.name} rows={3} defaultValue={f.value ?? ''} required={f.required} />
              ) : (
                <input id={`${id}${f.name}`} name={f.name} type={f.type === 'money' ? 'text' : (f.type ?? 'text')} inputMode={f.type === 'money' ? 'decimal' : undefined} min={f.type === 'number' ? 0 : undefined} max={f.max} defaultValue={f.value ?? ''} required={f.required} autoFocus={!!title && i === 0} list={f.suggest && `${id}${f.name}-list`} />
              )}
              {f.suggest && (
                <datalist id={`${id}${f.name}-list`}>
                  {f.suggest.map((s) => (
                    <option key={s} value={s} />
                  ))}
                </datalist>
              )}
            </label>
          ),
        )}
        {reason && (
          <label className="wide" htmlFor={`${id}reason`}>
            Reason, kept permanently
            <input id={`${id}reason`} name="reason" autoFocus={!!title && !fields?.length} value={why} onChange={(e) => setWhy(e.target.value)} />
          </label>
        )}
      </div>
      {children}
      <div className="row">
        <button className={danger ? 'danger' : 'primary'} disabled={busy || (reason && !why.trim())}>
          {submit}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}

/** Runs a change, keeps what went wrong for the screen, and says whether it worked. */
export function useRun(after: () => void) {
  const [problem, setProblem] = useState('')
  const run = async (work: () => Promise<unknown>): Promise<boolean> => {
    setProblem('')
    try {
      await work()
    } catch (e) {
      setProblem((e as Error).message)
      tell(`That did not go through. ${(e as Error).message}`, true)
      return false
    }
    tell('Done')
    after()
    return true
  }
  return { problem, run }
}

/** ``key`` names the answer across the whole admin: two different questions must never share one. */
export function useLoad<T>(load: () => Promise<T>, key: string) {
  const [got, setGot] = useState<{ key: string; data: T } | null>(null)
  const [failed, setFailed] = useState<{ key: string; message: string } | null>(null)
  const [turn, setTurn] = useState(0)
  const again = useCallback(() => setTurn((n) => n + 1), [])
  useEffect(() => {
    let current = true
    const since = keepingAge()
    load().then(
      (value) => {
        keep(key, value, since)
        if (!current) return
        setGot({ key, data: value })
        setFailed(null)
      },
      (e: Error) => {
        if (current) setFailed({ key, message: e.message })
      },
    )
    return () => {
      current = false
    }
    // `load` is rebuilt on every render; the key and the turn say when the answer can differ.
  }, [key, turn])
  // An answer belongs to what was asked: last month's figures are never shown, or downloaded, under this month's name.
  // Until it is read again, a screen shows what it showed last time rather than going blank.
  return { data: got?.key === key ? got.data : (recall<T>(key) ?? null), error: failed?.key === key ? failed.message : '', again }
}
