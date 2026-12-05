import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'

export const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—')

export const Card = ({ title, side, children }: { title: string; side?: ReactNode; children: ReactNode }) => (
  <section className="card">
    <div className="row spread">
      <h2>{title}</h2>
      {side}
    </div>
    {children}
  </section>
)

export const Table = ({ head, empty, onHead, children }: { head: string[]; empty?: boolean; onHead?: (label: string) => void; children: ReactNode }) => (
  <div className="scroll">
    <table>
      <thead>
        <tr>
          {head.map((h, i) => (
            <th key={h}>
              {onHead && i > 0 ? (
                <button className="head" onClick={() => onHead(h)}>
                  {h}
                </button>
              ) : (
                h
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {empty ? (
          <tr>
            <td colSpan={head.length} className="muted">
              Nothing here yet.
            </td>
          </tr>
        ) : (
          children
        )}
      </tbody>
    </table>
  </div>
)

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

/** A change that needs a reason, kept permanently. Asked for on the page, not in a browser dialog. */
export function Reason({ title, withMessage, onSubmit, onCancel }: { title: string; withMessage?: boolean; onSubmit: (reason: string, message: string) => void; onCancel: () => void }) {
  const [reason, setReason] = useState('')
  const [message, setMessage] = useState('')
  function submit(event: FormEvent) {
    event.preventDefault()
    if (reason.trim()) onSubmit(reason.trim(), message.trim())
  }
  return (
    <form className="once" onSubmit={submit} aria-label={title}>
      <b>{title}</b>
      <label>
        Reason, kept permanently
        <input autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      {withMessage && (
        <label>
          Message the firm will see
          <input value={message} onChange={(e) => setMessage(e.target.value)} />
        </label>
      )}
      <div className="row">
        <button className="primary" disabled={!reason.trim()}>
          Confirm
        </button>
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}

export function useLoad<T>(load: () => Promise<T>, key: string) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [turn, setTurn] = useState(0)
  const again = useCallback(() => setTurn((n) => n + 1), [])
  useEffect(() => {
    let current = true
    load().then(
      (value) => {
        if (!current) return
        setData(value)
        setError('')
      },
      (e: Error) => {
        if (current) setError(e.message)
      },
    )
    return () => {
      current = false
    }
    // `load` is rebuilt on every render; the key and the turn say when the answer can differ.
  }, [key, turn])
  return { data, error, again }
}
