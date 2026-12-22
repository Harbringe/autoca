// Tables 11A and 11B of the GSTR-1: tax on money received before the invoice, and the same money once an invoice is raised for it.
// Goods have been outside this since November 2017; it is for services. A person enters it, by state and rate.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { gstAdvances, useAdvanceActions, type Advance } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { formatDate, formatPaise, parseRupees } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

const KIND: Record<Advance['kind'], string> = { RECEIVED: 'Received, no invoice yet (11A)', ADJUSTED: 'Now invoiced (11B)' }
const EMPTY = { kind: 'RECEIVED' as Advance['kind'], place_of_supply: '', rate: '18', amount: '', corrects: '', note: '' }

export function GstAdvances({ clientId, registration, month, states }: { clientId: string; registration: string; month: string; states: { code: string; name: string }[] }) {
  const { can } = useSession()
  const query = useQuery(gstAdvances(clientId, registration, month))
  const { add, remove } = useAdvanceActions(clientId, registration)
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY)
  const data = query.data
  if (!data) return null
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const put = (change: Partial<typeof EMPTY>) => setForm({ ...form, ...change })

  function submit() {
    const paise = form.amount.trim() ? parseRupees(form.amount) : 0
    if (paise === null) return void toast.error('Amounts are in rupees, like 1500 or 1500.50.')
    add.mutate(
      { month, kind: form.kind, place_of_supply: form.place_of_supply, rate: form.rate, amount_paise: paise, corrects: form.corrects || null, note: form.note },
      { onSuccess: () => { setForm(EMPTY); setOpen(false); toast.success('Saved') }, onError: fail },
    )
  }

  return (
    <section aria-label="Tax on advances" className="grid gap-2 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">11 · Tax on advances for services</h4>
        {can('gst.prepare') && !open && <Button size="sm" variant="outline" onClick={() => setOpen(true)}>Enter an advance</Button>}
      </div>
      {data.rows.length === 0 && !open && <p className="text-muted-foreground">None entered for this period.</p>}
      {data.rows.length > 0 && (
        <ul className="grid gap-1" aria-label="Advances entered">
          {data.rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-x-3">
              <span>{KIND[r.kind]}</span>
              <span>{states.find((s) => s.code === r.place_of_supply)?.name ?? r.place_of_supply} at {Number(r.rate)}%</span>
              <span className="tabular-nums">{formatPaise(r.amount_paise)} + {formatPaise(r.tax_paise)} tax</span>
              {r.corrects && <span className="text-muted-foreground">corrects {r.corrects}</span>}
              {r.note && <span className="text-muted-foreground">{r.note}</span>}
              {can('gst.prepare') && (
                <Button size="sm" variant="ghost" disabled={remove.isPending} aria-label={`Remove the advance of ${formatPaise(r.amount_paise)}`} onClick={() => remove.mutate(r.id, { onError: fail })}>
                  Remove
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {data.unapplied.length > 0 && (
        <p className="text-muted-foreground">
          Receipts booked as advances and not yet set against a bill: {data.unapplied.slice(0, 5).map((u) => `${u.party} ${formatPaise(u.amount_paise)} on ${formatDate(u.date)}`).join('; ')}
          {data.unapplied.length > 5 ? ` and ${data.unapplied.length - 5} more` : ''}. Enter the ones for services.
        </p>
      )}
      {open && (
        <div className="grid gap-2">
          <div className="flex flex-wrap items-end gap-2">
            <Select aria-label="What it is" className="h-9 w-auto" value={form.kind} onChange={(e) => put({ kind: e.target.value as Advance['kind'] })}>
              {Object.entries(KIND).map(([code, name]) => (
                <option key={code} value={code}>{name}</option>
              ))}
            </Select>
            <Select aria-label="State of the advance" className="h-9 w-auto" value={form.place_of_supply} onChange={(e) => put({ place_of_supply: e.target.value })}>
              <option value="" disabled>Choose a state</option>
              {states.map((s) => (
                <option key={s.code} value={s.code}>{s.code} {s.name}</option>
              ))}
            </Select>
            <Input aria-label="Rate of the advance, %" className="w-20" inputMode="decimal" value={form.rate} onChange={(e) => put({ rate: e.target.value })} />
            <Input aria-label="Amount without tax" placeholder="Amount without tax" className="w-44" inputMode="decimal" value={form.amount} onChange={(e) => put({ amount: e.target.value })} />
            <Input aria-label="Corrects the return of" type="month" className="w-40" value={form.corrects} onChange={(e) => put({ corrects: e.target.value })} />
            <Input aria-label="Note on the advance" placeholder="Note" className="w-48" value={form.note} onChange={(e) => put({ note: e.target.value })} />
          </div>
          <p className="text-xs text-muted-foreground">Fill the month only to replace the figure an earlier, filed return gave for this state and rate.</p>
          <div className="flex gap-2">
            <Button size="sm" loading={add.isPending} disabled={!form.place_of_supply || !form.rate} onClick={submit}>Save the advance</Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Close</Button>
          </div>
        </div>
      )}
    </section>
  )
}
