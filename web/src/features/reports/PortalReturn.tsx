// The GSTR-3B or the GSTR-9 on its way to the portal: the return's own rows, typing what the books do not hold, then save, compare,
// pay (GSTR-3B: exactly the split shown, approved by a senior) and file with the signatory's OTP. Every step is a button a person presses.

import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import type { GstinRow } from '@/api/queries/books'
import { portalReturn, useReturnStep, type Payment, type PortalReturnState, type ReturnForm, type ReturnStep, type Use } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { PortalConnection } from '@/features/gst/PortalConnection'
import { formatDateTime, formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'
import { Challan } from './Challan'
import { figuresOf } from './figures'
import { ReturnSheet } from './ReturnSheet'
import { TaxByPeriod } from './TaxByPeriod'

const TITLE: Record<ReturnForm, string> = { gstr3b: 'GSTR-3B', gstr9: 'GSTR-9' }
const headName = (head: string) => (head === 'cess' ? 'cess' : head.toUpperCase())

export function Lines({ lines, label, bad }: { lines?: string[]; label: string; bad?: boolean }) {
  if (!lines?.length) return null
  return (
    <ul className="grid gap-1" aria-label={label}>
      {lines.map((line) => (
        <li key={line} className="flex items-start gap-2">
          <AlertTriangle className={`mt-0.5 size-4 shrink-0 ${bad ? 'text-destructive' : 'text-muted-foreground'}`} aria-hidden />
          {line}
        </li>
      ))}
    </ul>
  )
}

function Split({ title, uses, words }: { title: string; uses?: Use[]; words: (u: Use) => string }) {
  if (!uses?.length) return null
  return (
    <div>
      <p className="font-medium">{title}</p>
      <ul>
        {uses.map((u) => (
          <li key={words(u)} className="flex justify-between gap-4">
            <span>{words(u)}</span>
            <span className="tabular-nums">{formatPaise(u.paise)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

const named = (u: Use) => `${headName(u.head)} ${u.kind ?? ''}${u.reverse_charge ? ', reverse charge' : ''}`

function PaymentSplit({ split }: { split: Payment }) {
  return (
    <div className="grid max-w-3xl gap-4 sm:grid-cols-2">
      <Split title="From the credit ledger" uses={split.credit} words={(u) => `${headName(u.head)} with ${headName(u.from ?? '')} credit`} />
      <Split title="From the cash ledger" uses={split.cash} words={named} />
      <Split title="Met from an earlier return’s negative balance" uses={split.from_earlier} words={named} />
      <Split title="Below nothing, kept by the portal for the same tax later" uses={split.carried} words={named} />
    </div>
  )
}

export function PortalReturn({ clientId, registration, form, period }: { clientId: string; registration: GstinRow; form: ReturnForm; period: string }) {
  const { can } = useSession()
  const query = useQuery(portalReturn(clientId, registration.id, form, period))
  const step = useReturnStep(clientId, registration.id, form, period)
  const [last, setLast] = useState<PortalReturnState | null>(null)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [open, setOpen] = useState(form === 'gstr9')
  const [rule86b, setRule86b] = useState(false)
  const [agreed, setAgreed] = useState('')
  const [pan, setPan] = useState('')
  const [otp, setOtp] = useState('')
  const [gstin, setGstin] = useState('')
  const title = TITLE[form]
  if (query.error) return <p className="text-muted-foreground">{title} on the portal: {messageOf(query.error)}</p>
  const s = query.data
  if (!s) return null

  const prepare = can('gst.prepare')
  const senior = can('gst.sign_off')
  const filed = s.status === 'FILED'
  const fixed = filed || s.status === 'PAID'
  const typing = Object.keys(edits).length > 0
  const off = (last?.errors?.length ?? 0) + (last?.differences?.length ?? 0) > 0
  const plan = s.status === 'SAVED' && !s.is_nil && !typing ? last?.to_pay : null
  // A GSTR-9's late fee is paid in the act of filing it.
  const fee = form === 'gstr9' && s.status === 'PROCEEDED' && !typing ? last?.to_pay : null
  const nilWithFee = s.is_nil && !!fee?.cash?.length
  const feeReady = !fee || (!nilWithFee && !fee.short?.length && !!fee.approve && agreed === fee.approve)
  const ready =
    !filed && !typing && !s.books_changed && !off &&
    (form === 'gstr9' ? s.status === 'PROCEEDED' : (s.status === 'PAID' && !s.breakup_needed) || (s.status === 'SAVED' && (s.is_nil || !!last?.nothing_to_pay)))

  function run(name: ReturnStep | 'figures', body: object, done: string) {
    step.mutate(
      { name, body },
      {
        onSuccess: (got) => {
          // Typing, or asking for an OTP, says nothing new about the portal.
          if (got) {
            setLast(got)
            setAgreed('')
          }
          if (name === 'figures') setEdits({})
          toast.success(got?.status === 'FILED' && name !== 'file' ? `The portal says this ${title} is already filed` : done)
        },
        onError: (e) => {
          if (name !== 'evc' && name !== 'file' && name !== 'figures') setLast(null)
          toast.error(messageOf(e))
        },
      },
    )
  }

  function saveFigures() {
    const rows = figuresOf(s?.typed ?? {}, edits)
    if (!rows) return void toast.error('Amounts are in rupees and not below nought, like 1500 or 1500.50.')
    run('figures', { rows }, 'Figures kept')
  }

  return (
    <section aria-label={`${title} on the portal`} className="grid gap-3 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">{title} on the GST portal</h4>
        {form === 'gstr3b' && (
          <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? 'Hide the return’s rows' : 'Show the return’s rows'}
          </Button>
        )}
      </div>
      {filed && (
        <p className="flex items-center gap-2">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden />
          {s.is_nil ? 'Nil return filed' : 'Filed'}{s.filed_at ? ` ${formatDateTime(s.filed_at)}` : ''}. Acknowledgement {s.ack_num}.
        </p>
      )}
      <Lines lines={s.problems} label={`To put right in the ${title}`} bad />
      <Lines lines={s.remarks} label={`About the ${title}`} />
      {open && (
        <div className="grid gap-3 overflow-x-auto">
          <ReturnSheet title={title} rows={s.rows} canType={prepare && !fixed} edits={edits} setEdits={setEdits} />
          {form === 'gstr3b' && prepare && !fixed && <ByState onAdd={(key) => setEdits({ ...edits, [`${key}|txval`]: '', [`${key}|iamt`]: '' })} edits={edits} setEdits={setEdits} />}
          {typing && (
            <div className="flex gap-2">
              <Button size="sm" loading={step.isPending} onClick={saveFigures}>Keep these figures</Button>
              <Button size="sm" variant="ghost" onClick={() => setEdits({})}>Put them back</Button>
            </div>
          )}
        </div>
      )}
      {!s.enabled && !filed && <p className="text-muted-foreground">Sending the {title} to the portal is not switched on for this server.</p>}
      {form === 'gstr9' && prepare && !filed && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" disabled={step.isPending || typing} onClick={() => run('fetch', {}, 'The portal’s figures are here')}>Bring the portal’s figures</Button>
          <span className="text-muted-foreground">{s.fetched_at ? `Brought ${formatDateTime(s.fetched_at)}.` : 'The return starts from what the portal worked out for the year.'}</span>
        </div>
      )}
      {!filed && (s.enabled || form === 'gstr9') && (
        <dl>
          <PortalConnection clientId={clientId} />
        </dl>
      )}
      {s.enabled && !filed && (
        <>
          {s.saved_at && (
            <p className="text-muted-foreground">
              {s.is_nil ? 'Ready to file as a nil return.' : `Saved on the portal ${formatDateTime(s.saved_at)}.`}
              {s.books_changed ? ' The figures have changed since: save again.' : ''}
            </p>
          )}
          {prepare && !fixed && (
            <div className="flex flex-wrap gap-2">
              {s.nil_possible ? (
                <Button size="sm" disabled={step.isPending || typing || s.is_nil} onClick={() => run('nil', {}, 'Nil return ready to file')}>Prepare a nil return</Button>
              ) : (
                <Button size="sm" disabled={step.isPending || typing || s.problems.length > 0} onClick={() => run('save', {}, 'Saved on the portal')}>Save on the portal</Button>
              )}
              {form === 'gstr9' && s.nil_possible && (
                <Button size="sm" variant="outline" disabled={step.isPending || typing} onClick={() => run('save', {}, 'Saved on the portal')}>Save as an ordinary return</Button>
              )}
              <Button size="sm" variant="outline" disabled={step.isPending || typing || !s.status} onClick={() => run('check', { rule_86b: rule86b }, 'Compared with the portal')}>Compare with the portal</Button>
              {form === 'gstr9' && (
                <Button size="sm" variant="outline" disabled={step.isPending || typing || s.status !== 'SAVED' || s.books_changed} onClick={() => run('proceed', {}, 'The portal has closed the figures')}>
                  Finish the figures on the portal
                </Button>
              )}
            </div>
          )}
          {s.status === 'PAID' && prepare && (
            <div>
              <Button size="sm" variant="outline" disabled={step.isPending} onClick={() => run('check', { rule_86b: rule86b }, 'Compared with the portal')}>Compare with the portal</Button>
            </div>
          )}
          {last?.portal_state === 'pending' && <p role="status">The portal is still working on it. Compare again in a minute.</p>}
          {last?.portal_state === 'processed' && !off && !last.is_nil && <p role="status">The portal has the same figures.</p>}
          <Lines lines={[...(last?.errors ?? []), ...(last?.differences ?? [])]} label="Where the portal differs" bad />
          <Lines lines={last?.warnings} label="The portal worked out" />
          {s.paid_at && s.payment && (
            <div className="grid gap-2">
              <p>{form === 'gstr9' ? 'The late fee' : 'The tax'} was paid {formatDateTime(s.paid_at)}.</p>
              <PaymentSplit split={s.payment} />
            </div>
          )}
          {plan && (
            <div className="grid gap-3 border-t border-border-strong pt-3" aria-label="Payment" role="group">
              <PaymentSplit split={plan} />
              {(plan.short?.length ?? 0) > 0 ? (
                <Challan short={plan.short} />
              ) : (
                senior && (
                  <>
                    <p>This is taken from the taxpayer’s ledgers on the portal at once and cannot be undone.</p>
                    <Checkbox label="I approve exactly this split" checked={!!plan.approve && agreed === plan.approve} onChange={(e) => setAgreed(e.target.checked ? (plan.approve ?? '') : '')} />
                    <div>
                      <Button size="sm" disabled={step.isPending || !plan.approve || agreed !== plan.approve || s.books_changed || off} onClick={() => run('pay', { approve: plan.approve, rule_86b: !!plan.rule_86b }, 'The tax is paid')}>
                        {plan.cash?.length || plan.credit?.length ? 'Pay the tax' : 'Set the return off'}
                      </Button>
                    </div>
                  </>
                )
              )}
              {(plan.rule_86b_may_apply || plan.rule_86b) && prepare && (
                <Checkbox
                  label="Rule 86B applies: pay at least 1% of the tax in cash" checked={!!plan.rule_86b} disabled={step.isPending}
                  onChange={(e) => { setRule86b(e.target.checked); run('check', { rule_86b: e.target.checked }, 'Worked out again') }}
                />
              )}
            </div>
          )}
          {last?.nothing_to_pay && s.status === 'SAVED' && <p>Nothing is due on this return.</p>}
          {s.breakup_needed && !last?.breakup && <p>Compare with the portal once more, to confirm which months the tax belongs to. The portal asks for it before filing.</p>}
          {last?.breakup && (
            <TaxByPeriod key={last.breakup.confirmed_at ?? 'open'} breakup={last.breakup} canConfirm={prepare && !filed} busy={step.isPending} onConfirm={(rows) => run('breakup', { rows }, 'Kept on the portal')} />
          )}
          {fee && (
            <div className="grid gap-3 border-t border-border-strong pt-3" aria-label="Late fee" role="group">
              <Split title="Late fee, from the cash ledger" uses={fee.cash} words={named} />
              {nilWithFee && <p role="alert" className="text-destructive">With a late fee it cannot be filed as a nil return. Use “Save as an ordinary return”, then finish the figures again.</p>}
              {fee.short?.length ? <Challan short={fee.short} /> : senior && (
                <Checkbox label="I approve this late fee: filing takes it from the cash ledger" checked={!!fee.approve && agreed === fee.approve} onChange={(e) => setAgreed(e.target.checked ? (fee.approve ?? '') : '')} />
              )}
            </div>
          )}
          {ready && senior && (
            <div className="grid gap-2 border-t border-border-strong pt-2">
              <p>Filing cannot be undone. The authorised signatory receives an OTP from the portal.</p>
              <div className="flex flex-wrap items-end gap-2">
                <Input aria-label={`${title}: signatory's PAN`} placeholder="Signatory's PAN" className="w-40" value={pan} onChange={(e) => setPan(e.target.value.toUpperCase())} />
                <Button size="sm" variant="outline" disabled={pan.length !== 10 || step.isPending || nilWithFee || !!fee?.short?.length} onClick={() => run('evc', { pan }, 'OTP sent to the signatory')}>Send the OTP</Button>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <Input aria-label={`${title}: OTP`} placeholder="OTP" autoComplete="one-time-code" inputMode="numeric" className="w-28" value={otp} onChange={(e) => setOtp(e.target.value)} />
                <Input aria-label={`${title}: type the GSTIN to confirm`} placeholder={`Type ${registration.gstin} to confirm`} className="w-72" value={gstin} onChange={(e) => setGstin(e.target.value.toUpperCase())} />
                <Button size="sm" disabled={pan.length !== 10 || !otp || gstin !== registration.gstin || step.isPending || !feeReady} onClick={() => run('file', { pan, otp, gstin, ...(fee?.approve ? { approve: fee.approve } : {}) }, `${title} filed`)}>
                  File {title}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  )
}

const KINDS = [['comp', 'composition dealers'], ['uin', 'UIN holders (embassies and the like)']] as const

/** Table 3.2 asks, state by state, for sales the books cannot tell apart: to composition dealers and to UIN holders. */
function ByState({ edits, setEdits, onAdd }: { edits: Record<string, string>; setEdits: (next: Record<string, string>) => void; onAdd: (key: string) => void }) {
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>('comp')
  const [state, setState] = useState('')
  const added = [...new Set(Object.keys(edits).filter((at) => /^(comp|uin):\d\d\|/.test(at)).map((at) => at.split('|')[0]!))]
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
        <span>Interstate sales to</span>
        <select aria-label="Sold to" className="h-9 rounded-md border border-border-strong bg-transparent px-2" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          {KINDS.map(([code, name]) => (
            <option key={code} value={code}>{name}</option>
          ))}
        </select>
        <span>in state</span>
        <Input aria-label="State code for table 3.2" placeholder="27" maxLength={2} inputMode="numeric" className="w-16" value={state} onChange={(e) => setState(e.target.value)} />
        <Button size="sm" variant="outline" disabled={!/^\d\d$/.test(state)} onClick={() => { onAdd(`${kind}:${state}`); setState('') }}>Add the state</Button>
      </div>
      {added.map((key) => (
        <div key={key} className="flex flex-wrap items-center gap-2">
          <span>{KINDS.find(([k]) => key.startsWith(k))?.[1]}, state {key.slice(-2)}</span>
          {([['txval', 'Value'], ['iamt', 'IGST']] as const).map(([c, label]) => (
            <Input key={c} aria-label={`${key}: ${label}`} placeholder={label} inputMode="decimal" className="w-32" value={edits[`${key}|${c}`] ?? ''} onChange={(e) => setEdits({ ...edits, [`${key}|${c}`]: e.target.value })} />
          ))}
        </div>
      ))}
    </div>
  )
}
