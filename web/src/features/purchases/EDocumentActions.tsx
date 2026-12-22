// What can be done at NIC for one sale: register or cancel its e-invoice; make, move, extend or cancel its e-way bill; print either.
// Each of these reaches the government's register at once, so each asks a second time.

import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { useEDocumentActions, type BillEDocument } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { formatDateTime } from '@/lib/format'
import { toast } from '@/lib/toast'
import { openExternal } from '@/platform/links'
import { useSession } from '@/session/session'

interface Step {
  step: string
  words: string
  confirm: string
  done: string
  reasons?: [string, string][]
  fields?: { key: string; label: string; type?: string; optional?: boolean }[]
}

const PLACE = [{ key: 'place', label: 'Goods are now at' }, { key: 'state', label: 'State code there' }]
const STEPS: Record<'register' | 'cancelIrn' | 'eway' | 'cancelEway' | 'vehicle' | 'transporter' | 'extend', Step> = {
  register: { step: 'irn', words: 'This registers the invoice with the government. It can be cancelled for 24 hours, and can never be changed.', confirm: 'Register it', done: 'E-invoice registered' },
  cancelIrn: {
    step: 'irn/cancel', words: 'The invoice number can never be registered again: book the sale under a new number.', confirm: 'Cancel it', done: 'E-invoice cancelled',
    reasons: [['1', 'Duplicate'], ['2', 'Data entry mistake'], ['3', 'Order cancelled'], ['4', 'Other']],
  },
  eway: { step: 'eway', words: 'This makes the e-way bill with the transport details above. It can be cancelled for 24 hours.', confirm: 'Make it', done: 'E-way bill made' },
  cancelEway: {
    step: 'eway/cancel', words: 'Goods cannot travel on it after this.', confirm: 'Cancel it', done: 'E-way bill cancelled',
    reasons: [['1', 'Duplicate'], ['2', 'Order cancelled'], ['3', 'Data entry mistake'], ['4', 'Other']],
  },
  vehicle: {
    step: 'eway/vehicle', words: 'The goods go on in this vehicle.', confirm: 'Change it', done: 'Vehicle changed', fields: [{ key: 'vehicle_no', label: 'New vehicle number' }, ...PLACE],
    reasons: [['4', 'First time'], ['1', 'Breakdown'], ['2', 'Transshipment'], ['3', 'Other']],
  },
  transporter: { step: 'eway/transporter', words: 'The new transporter can then give the vehicle.', confirm: 'Hand it over', done: 'Transporter changed', fields: [{ key: 'transporter_id', label: 'New transporter id' }] },
  extend: {
    step: 'eway/extend', words: 'Only from 8 hours before it ends to 8 hours after.', confirm: 'Extend it', done: 'Validity extended',
    fields: [{ key: 'vehicle_no', label: 'Vehicle number now' }, ...PLACE, { key: 'pin', label: 'Pincode there' }, { key: 'distance_km', label: 'Distance still to go (km)' }],
    reasons: [['4', 'Transshipment'], ['5', 'Accident'], ['1', 'Natural calamity'], ['2', 'Law and order'], ['99', 'Other']],
  },
}

export function EDocumentActions({ clientId, billId, state: s, details, missing }: {
  clientId: string
  billId: string
  state: BillEDocument
  /** What is filled in on the dialog. */
  details: Record<string, string | number>
  /** What the e-invoice still needs. */
  missing: string[]
}) {
  const { can } = useSession()
  const { act, pdf } = useEDocumentActions(clientId, billId)
  const [asking, setAsking] = useState<keyof typeof STEPS | null>(null)
  const [form, setForm] = useState<Record<string, string>>({})
  const registered = !!s.irn && !s.irn_cancelled_at
  const moving = !!s.ewb_no && !s.ewb_cancelled_at
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const step = asking ? STEPS[asking] : null
  const ready = !step || ((!step.reasons || (!!form.reason && !!form.remark?.trim())) && (step.fields ?? []).every((f) => !!form[f.key]?.trim()))

  function ask(name: keyof typeof STEPS) {
    setForm({})
    setAsking(name)
  }

  function go() {
    if (!step) return
    const typed = Object.fromEntries(Object.entries(form).map(([k, v]) => [k, v.trim()]))
    const body = asking === 'register' || asking === 'eway' ? details : { ...typed, ...(typed.distance_km ? { distance_km: Number(typed.distance_km) } : {}) }
    act.mutate({ step: step.step, body }, { onSuccess: () => { setAsking(null); toast.success(step.done) }, onError: fail })
  }

  const print = (which: 'einvoice' | 'eway') => pdf.mutate(which, { onSuccess: (got) => openExternal(got.url), onError: fail })
  const button = (name: keyof typeof STEPS, label: string, disabled = false) => (
    <Button size="sm" variant="outline" disabled={disabled || act.isPending} onClick={() => ask(name)}>{label}</Button>
  )

  return (
    <section aria-label="At the government's register" className="grid gap-2 rounded-md border border-line p-3">
      {registered && (
        <p>
          Registered as an e-invoice{s.irn_at ? ` ${formatDateTime(s.irn_at)}` : ''}. IRN <span className="num break-all">{s.irn}</span>
        </p>
      )}
      {s.irn_cancelled_at && <p>The e-invoice was cancelled {formatDateTime(s.irn_cancelled_at)}. This invoice number cannot be registered again.</p>}
      {moving && (
        <p>
          E-way bill <span className="num">{s.ewb_no}</span>. {s.ewb_valid_until ? `Valid until ${formatDateTime(s.ewb_valid_until)}.` : 'Not valid for travel until a vehicle is given.'}
        </p>
      )}
      {s.ewb_cancelled_at && <p>E-way bill {s.ewb_no} was cancelled {formatDateTime(s.ewb_cancelled_at)}.</p>}
      {!s.logins.EINVOICE && !s.logins.EWAYBILL && <p className="text-muted-foreground">Add this GSTIN’s API login on the client’s GST page first.</p>}
      {s.can_issue && s.going === 'to_customer' && s.logins.EINVOICE && !s.logins.EWAYBILL && !s.irn && <p className="text-muted-foreground">For an e-way bill, register the e-invoice first, or add the e-way bill login on the client’s GST page.</p>}
      {can('gst.prepare') && (
        <div className="flex flex-wrap gap-2">
          {s.can_issue && !s.irn && button('register', 'Register the e-invoice', missing.length > 0 || !s.logins.EINVOICE)}
          {registered && <Button size="sm" variant="outline" loading={pdf.isPending} onClick={() => print('einvoice')}>Print the e-invoice</Button>}
          {registered && s.irn_cancellable && !moving && button('cancelIrn', 'Cancel the e-invoice')}
          {!moving && button('eway', 'Make the e-way bill', !s.can_travel || !(registered && s.going === 'to_customer' ? s.logins.EINVOICE : s.logins.EWAYBILL))}
          {moving && (
            <>
              <Button size="sm" variant="outline" loading={pdf.isPending} onClick={() => print('eway')}>Print the e-way bill</Button>
              {button('vehicle', 'Change the vehicle')}
              {button('transporter', 'Change the transporter')}
              {button('extend', 'Extend the validity')}
              {s.ewb_cancellable && button('cancelEway', 'Cancel the e-way bill')}
            </>
          )}
          {(registered || moving) && (
            <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => act.mutate({ step: 'refresh', body: {} }, { onSuccess: () => void toast.success('Up to date'), onError: fail })}>
              Look again
            </Button>
          )}
        </div>
      )}
      {step && (
        <div className="grid gap-2 border-t border-border-strong pt-2">
          <p>{step.words}</p>
          <div className="flex flex-wrap items-end gap-2">
            {step.fields?.map((f) => (
              <Input key={f.key} aria-label={f.label} placeholder={f.label} className="w-48" value={form[f.key] ?? ''} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
            ))}
            {step.reasons && (
              <>
                <Select aria-label="Reason" className="h-9 w-auto" value={form.reason ?? ''} onChange={(e) => setForm({ ...form, reason: e.target.value })}>
                  <option value="" disabled>Reason</option>
                  {step.reasons.map(([code, name]) => (
                    <option key={code} value={code}>{name}</option>
                  ))}
                </Select>
                <Input aria-label="Remark" placeholder="Remark" maxLength={50} className="w-56" value={form.remark ?? ''} onChange={(e) => setForm({ ...form, remark: e.target.value })} />
              </>
            )}
          </div>
          <div className="flex gap-2">
            <Button size="sm" loading={act.isPending} disabled={!ready} onClick={go}>{step.confirm}</Button>
            <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => setAsking(null)}>Leave it</Button>
          </div>
        </div>
      )}
    </section>
  )
}
