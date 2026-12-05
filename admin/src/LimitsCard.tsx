import { useState, type FormEvent } from 'react'
import type { Limits } from './api'
import { Card } from './ui'

/** A firm's limits and trial end. Empty means no limit. */
export function LimitsCard({ limits, onSave }: { limits: Limits; onSave: (body: Record<string, string>) => void }) {
  const [form, setForm] = useState({
    max_members: String(limits.max_members ?? ''),
    max_clients: String(limits.max_clients ?? ''),
    trial_ends_on: limits.trial_ends_on ?? '',
  })
  const [reason, setReason] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    onSave({ ...form, reason: reason.trim() })
    setReason('')
  }

  const field = (key: keyof typeof form, label: string, type: string) => (
    <label>
      {label}
      <input type={type} min={type === 'number' ? 1 : undefined} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </label>
  )

  return (
    <Card title="Limits and trial">
      <form className="row" onSubmit={submit}>
        {field('max_members', 'People allowed', 'number')}
        {field('max_clients', 'Clients allowed', 'number')}
        {field('trial_ends_on', 'Trial ends on', 'date')}
        <label>
          Why the change
          <input value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <button className="primary" disabled={!reason.trim()}>
          Save limits
        </button>
      </form>
      <p className="muted">Leave a box empty for no limit.</p>
    </Card>
  )
}
