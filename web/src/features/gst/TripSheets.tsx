// Consolidated e-way bills: one paper for a vehicle carrying the goods of several. It changes none of them and cannot be cancelled; when the
// goods change vehicle it is made again under a new number.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { tripSheets, useTripActions } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Checkbox, Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { formatDateTime, formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

const MODES = [['ROAD', 'Road'], ['RAIL', 'Rail'], ['AIR', 'Air'], ['SHIP', 'Ship']] as const
const REASONS = [['1', 'Breakdown'], ['2', 'Transshipment'], ['3', 'Other']] as const
type Form = Record<string, string>

/** The vehicle and where it sets out from, as the server takes them; null while something is missing. */
export function movingOf(form: Form): Record<string, string> | null {
  const get = (key: string) => form[key]?.trim() ?? ''
  const mode = get('mode') || 'ROAD'
  if (!get('place') || !/^\d\d$/.test(get('state'))) return null
  if (mode === 'ROAD') return get('vehicle_no') ? { mode, place: get('place'), state: get('state'), vehicle_no: get('vehicle_no') } : null
  if (!get('transport_doc_no') || !get('transport_doc_date')) return null
  return { mode, place: get('place'), state: get('state'), transport_doc_no: get('transport_doc_no'), transport_doc_date: get('transport_doc_date') }
}

function Moving({ form, setForm }: { form: Form; setForm: (next: Form) => void }) {
  const box = (key: string, label: string, width = 'w-44', type?: string) => (
    <Input aria-label={label} placeholder={label} type={type} className={width} value={form[key] ?? ''} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
  )
  return (
    <>
      <Select aria-label="Goes by" className="h-9 w-auto" value={form.mode ?? 'ROAD'} onChange={(e) => setForm({ ...form, mode: e.target.value })}>
        {MODES.map(([code, name]) => (
          <option key={code} value={code}>{name}</option>
        ))}
      </Select>
      {(form.mode ?? 'ROAD') === 'ROAD' ? box('vehicle_no', 'Vehicle number') : (
        <>
          {box('transport_doc_no', 'Transport document no.')}
          {box('transport_doc_date', 'Transport document date', 'w-40', 'date')}
        </>
      )}
      {box('place', 'Sets out from')}
      {box('state', 'State code there', 'w-40')}
    </>
  )
}

export function TripSheets({ clientId, registration }: { clientId: string; registration: string }) {
  const { can } = useSession()
  const s = useQuery(tripSheets(clientId, registration)).data
  const { make, move, lookUp } = useTripActions(clientId, registration)
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<string[]>([])
  const [others, setOthers] = useState('')
  const [form, setForm] = useState<Form>({})
  const [sure, setSure] = useState(false)
  const [moving, setMoving] = useState<string | null>(null)
  const [number, setNumber] = useState('')
  if (!s) return null
  const prepare = can('gst.prepare')
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const typed = others.split(/[\s,]+/).filter(Boolean)
  const eways = [...new Set([...picked, ...typed])]
  const body = movingOf(form)
  const changing = s.made.find((m) => m.id === moving)
  const found = lookUp.data

  function close() {
    setPicked([])
    setOthers('')
    setForm({})
    setSure(false)
    setMoving(null)
  }

  return (
    <div className="grid gap-2 border-t border-line pt-2" role="group" aria-label="Consolidated e-way bills">
      <div className="flex flex-wrap items-center gap-2">
        <span>Consolidated e-way bills, for one vehicle carrying several</span>
        <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => { setOpen(!open); close() }}>{open ? 'Hide' : s.made.length ? `Show ${s.made.length}` : 'Open'}</Button>
      </div>
      {open && (
        <>
          {s.made.length > 0 && (
            <ul className="grid gap-1" aria-label="Made here">
              {s.made.map((m) => (
                <li key={m.id} className="flex flex-wrap items-center gap-2">
                  <span><span className="num">{m.number}</span>, {m.eways.length} e-way bills in {m.vehicle_no} from {m.place}, {formatDateTime(m.made_at)}</span>
                  {m.replaced_by ? <span className="text-muted-foreground">replaced by {m.replaced_by}</span> : prepare && (
                    <Button size="sm" variant="ghost" onClick={() => { close(); setMoving(m.id) }}>Change the vehicle</Button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {changing && (
            <div className="grid gap-2 rounded-md border border-line p-3" role="group" aria-label={`New vehicle for ${changing.number}`}>
              <p>The same e-way bills go on in another vehicle. NIC gives a new number in place of {changing.number}.</p>
              <div className="flex flex-wrap gap-2">
                <Moving form={form} setForm={setForm} />
                <Select aria-label="Reason" className="h-9 w-auto" value={form.reason ?? ''} onChange={(e) => setForm({ ...form, reason: e.target.value })}>
                  <option value="" disabled>Reason</option>
                  {REASONS.map(([code, name]) => (
                    <option key={code} value={code}>{name}</option>
                  ))}
                </Select>
                <Input aria-label="Remark" placeholder="Remark" maxLength={50} className="w-56" value={form.remark ?? ''} onChange={(e) => setForm({ ...form, remark: e.target.value })} />
              </div>
              <div className="flex gap-2">
                <Button
                  size="sm" loading={move.isPending} disabled={!body || !form.reason || !form.remark?.trim()}
                  onClick={() => move.mutate({ id: changing.id, body: { ...body, reason: form.reason, remark: form.remark?.trim() } }, { onSuccess: () => { close(); toast.success('Vehicle changed') }, onError: fail })}
                >
                  Change it
                </Button>
                <Button size="sm" variant="ghost" onClick={close}>Leave it</Button>
              </div>
            </div>
          )}
          {prepare && !changing && (
            <div className="grid gap-2 rounded-md border border-line p-3" role="group" aria-label="Make a consolidated e-way bill">
              {s.can_go.length === 0 && <p className="text-muted-foreground">No e-way bill made here is in force now. Ones made elsewhere can be typed.</p>}
              {s.can_go.map((b) => (
                <Checkbox
                  key={b.ewb_no} label={`${b.ewb_no}: ${b.reference}, ${b.party}, ${formatPaise(b.total_paise)}`} checked={picked.includes(b.ewb_no)}
                  onChange={(e) => { setSure(false); setPicked(e.target.checked ? [...picked, b.ewb_no] : picked.filter((n) => n !== b.ewb_no)) }}
                />
              ))}
              <Input aria-label="Other e-way bill numbers" placeholder="Others, by their 12-digit numbers, with commas between" className="w-full max-w-lg" value={others} onChange={(e) => { setSure(false); setOthers(e.target.value) }} />
              <div className="flex flex-wrap gap-2"><Moving form={form} setForm={setForm} /></div>
              {sure && body ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span>One paper for {eways.length} e-way bills. It cannot be cancelled.</span>
                  <Button size="sm" loading={make.isPending} onClick={() => make.mutate({ ...body, eways }, { onSuccess: () => { close(); toast.success('Consolidated e-way bill made') }, onError: fail })}>Make it</Button>
                  <Button size="sm" variant="ghost" onClick={() => setSure(false)}>Leave it</Button>
                </div>
              ) : (
                <div>
                  <Button size="sm" variant="secondary" disabled={eways.length < 2 || !eways.every((n) => /^\d{12}$/.test(n)) || !body} onClick={() => setSure(true)}>Put them on one</Button>
                </div>
              )}
            </div>
          )}
          {prepare && (
            <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); lookUp.mutate(number.trim(), { onError: fail }) }}>
              <Input aria-label="Consolidated e-way bill to look up" placeholder="Look one up by its number" className="w-64" value={number} onChange={(e) => setNumber(e.target.value)} />
              <Button size="sm" variant="secondary" type="submit" loading={lookUp.isPending} disabled={!/^\d{10,12}$/.test(number.trim())}>Look up</Button>
            </form>
          )}
          {found && (
            <div role="status">
              <p>{found.number}: {found.vehicle_no} from {found.place}{found.status === 'cancelled' ? ', cancelled' : ''}.</p>
              <ul className="list-disc pl-5">
                {found.bills.map((b) => (
                  <li key={b.ewb_no}>{b.ewb_no}: {b.reference}, {[b.from_name, b.to_name].filter(Boolean).join(' to ')} {formatPaise(b.total_paise)}{b.active ? '' : ', no longer in force'}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </div>
  )
}
