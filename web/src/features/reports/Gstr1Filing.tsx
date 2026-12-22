// Sending the month's GSTR-1 to the GST portal: what blocks it, upload, compare, the portal's summary, then filing with the
// signatory's OTP. With no sales it is a nil return: summary, then filing. Each step is a button a person presses; filing also asks
// for the GSTIN to be typed again.

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { gstr1Filing, useGstr1Step, type Gstr1, type Gstr1FilingState } from '@/api/queries/books'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Gstr1Source } from './Gstr1Source'
import { PortalConnection } from '@/features/gst/PortalConnection'
import { formatDateTime, formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

function Said({ lines, blocking }: { lines: string[]; blocking?: boolean }) {
  if (lines.length === 0) return null
  return (
    <ul className="grid gap-1" aria-label={blocking ? 'To put right before uploading' : 'Worth checking'}>
      {lines.map((line) => (
        <li key={line} className="flex items-start gap-2">
          <AlertTriangle className={`mt-0.5 size-4 shrink-0 ${blocking ? 'text-destructive' : 'text-muted-foreground'}`} aria-hidden />
          {line}
        </li>
      ))}
    </ul>
  )
}

export function Gstr1Filing({ clientId, month, data }: { clientId: string; month: string; data: Gstr1 }) {
  const { can } = useSession()
  const registration = data.registration?.id ?? ''
  const state = useQuery(gstr1Filing(clientId, registration, month))
  const step = useGstr1Step(clientId, registration, month)
  const [result, setResult] = useState<(Gstr1FilingState & { for: string }) | null>(null)
  const [pan, setPan] = useState('')
  const [otp, setOtp] = useState('')
  const [gstin, setGstin] = useState('')
  const [clearing, setClearing] = useState(false)
  if (!registration) return null

  const s = state.data
  const last = result?.for === `${registration}/${month}` ? result : null
  const fromFile = !!s?.file
  const ours = fromFile ? 'the Tally file' : 'the books'
  const blocked = !fromFile && (data.checks?.blocking.length ?? 0) > 0
  const disagrees = (last?.differences?.length ?? 0) + (last?.errors?.length ?? 0) > 0
  const sent = s?.status === 'UPLOADED' || s?.status === 'PROCEEDED'

  function run(name: 'upload' | 'check' | 'proceed' | 'nil' | 'clear' | 'evc' | 'file', body: object, done: string) {
    step.mutate(
      { name, body },
      {
        onSuccess: (got) => {
          if (got) setResult({ ...got, for: `${registration}/${month}` })
          setClearing(false)
          // Any step may find that the return was already filed on the portal itself.
          toast.success(got?.status === 'FILED' && name !== 'file' ? 'The portal says this return is already filed' : done)
        },
        onError: (e) => {
          // What an earlier compare found may no longer be so; a refused OTP says nothing about it.
          if (name !== 'evc' && name !== 'file') setResult(null)
          toast.error(messageOf(e))
        },
      },
    )
  }

  return (
    <div className="grid gap-2 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">{s?.is_iff ? 'GST portal: invoice furnishing facility (IFF)' : 'GST portal'}</h4>
        <Link to={'/clients/$clientId/gst' as never} params={{ clientId } as never} search={{ sales: month, gstin: registration } as never} className="text-sm text-link hover:underline">
          Reconcile with the GSTR-1 on the portal
        </Link>
      </div>
      {s && <Gstr1Source clientId={clientId} registration={registration} month={month} state={s} onChanged={() => setResult(null)} />}
      {s?.is_iff && (
        <p className="text-muted-foreground">
          This GSTIN files by the quarter. For this month only sales and notes to registered buyers can be sent, so that they get their credit; the rest go with the
          quarter&apos;s GSTR-1. It is optional.
        </p>
      )}
      {(s?.carried?.length ?? 0) > 0 && (
        <div className="grid gap-1">
          <p>From earlier periods, this return also takes:</p>
          <ul className="list-disc pl-5" aria-label="Carried from earlier periods">
            {s?.carried?.map((c) => (
              <li key={`${c.what}-${c.month}-${c.how}`}>
                {c.what} of {c.month}: {c.how}
              </li>
            ))}
          </ul>
        </div>
      )}
      <Said lines={s?.remarks ?? []} />
      {!fromFile && <Said lines={data.checks?.blocking ?? []} blocking />}
      {!fromFile && <Said lines={data.checks?.warnings ?? []} />}
      {s && !s.enabled && <p className="text-muted-foreground">Sending returns to the portal is not switched on for this server.</p>}
      {s?.enabled && s.status === 'FILED' && (
        <p className="flex items-center gap-2">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden />
          {s.is_nil ? 'Nil return filed' : 'Filed'}{s.filed_at ? ` ${formatDateTime(s.filed_at)}` : ''}. Acknowledgement {s.ack_num}.
        </p>
      )}
      {s?.enabled && s.status === 'FILED' && s.books_changed && (
        <Said blocking lines={['The books have changed since this was filed. Put the difference in an amendment in a later month’s GSTR-1.']} />
      )}
      {s?.enabled && s.status !== 'FILED' && (
        <>
          <dl>
            <PortalConnection clientId={clientId} />
          </dl>
          {s.status === 'CLEARED' && <p className="text-muted-foreground">The portal's copy was cleared. Upload the return again.</p>}
          {s.status === 'PROCEEDED' && s.is_nil && (
            <p>{s.books_changed ? 'There are sales now, so this is no longer a nil return. Upload it.' : 'Ready to file as a nil return: nothing to report for this period.'}</p>
          )}
          {s.uploaded_at && !s.is_nil && s.status !== 'CLEARED' && (
            <p className="text-muted-foreground">
              Uploaded {formatDateTime(s.uploaded_at)}.{s.books_changed ? ` ${fromFile ? 'What is to be sent has' : 'The books have'} changed since: upload again.` : ''}
            </p>
          )}
          {can('gst.prepare') && (
            <div className="flex flex-wrap gap-2">
              {s.nil_possible ? (
                <Button size="sm" disabled={blocked || s.status === 'PROCEEDED' || step.isPending} onClick={() => run('nil', {}, 'Nil return ready to file')}>
                  Prepare a nil return
                </Button>
              ) : (
                <Button size="sm" disabled={blocked || step.isPending} onClick={() => run('upload', {}, 'Uploaded to the portal')}>
                  Upload to the portal
                </Button>
              )}
              <Button size="sm" variant="outline" disabled={!sent || step.isPending} onClick={() => run('check', {}, 'Compared with the portal')}>
                Compare with {ours}
              </Button>
              {!s.is_nil && (
                <Button size="sm" variant="outline" disabled={!sent || s.books_changed || step.isPending} onClick={() => run('proceed', {}, 'The portal is making its summary')}>
                  Make the portal summary
                </Button>
              )}
              {can('gst.sign_off') && sent && !clearing && (
                <Button size="sm" variant="outline" disabled={step.isPending} onClick={() => setClearing(true)}>
                  Clear the portal's copy
                </Button>
              )}
            </div>
          )}
          {clearing && (
            <div className="flex flex-wrap items-center gap-2" role="alert">
              <span>This removes everything saved on the portal for this return, including anything typed there.</span>
              <Button size="sm" variant="destructive" disabled={step.isPending} onClick={() => run('clear', {}, "The portal's copy is being cleared")}>
                Clear it
              </Button>
              <Button size="sm" variant="outline" onClick={() => setClearing(false)}>
                Keep it
              </Button>
            </div>
          )}
          {last?.portal_state === 'pending' && (
            <p role="status">
              {s.status === 'PROCEEDED' ? 'The portal is still making its summary. Compare again in a minute.' : 'The portal is still processing the upload. Compare again in a minute.'}
            </p>
          )}
          {last?.portal_state === 'processed' && last.differences?.length === 0 && !last.is_nil && <p role="status">The portal has what {ours} {fromFile ? 'has' : 'have'}.</p>}
          <Said lines={[...(last?.errors ?? []), ...(last?.differences ?? [])]} blocking />
          {(last?.notes?.length ?? 0) > 0 && (
            <div className="grid gap-1">
              <p className="text-muted-foreground">Look at these before filing. They do not stop it.</p>
              <Said lines={last?.notes ?? []} />
            </div>
          )}
          {last?.summary && last.summary.length > 0 && (
            <table className="w-full max-w-sm" aria-label="Portal summary">
              <thead>
                <tr className="text-left text-xs text-muted-foreground">
                  <th className="py-1 font-medium">On the portal</th>
                  <th className="py-1 text-right font-medium">Records</th>
                  <th className="py-1 text-right font-medium">Taxable</th>
                </tr>
              </thead>
              <tbody>
                {last.summary.map((row) => (
                  <tr key={String(row.sec_nm)} className="border-t border-border-strong">
                    <td className="py-1">{String(row.sec_nm)}</td>
                    <td className="py-1 text-right tabular-nums">{String(row.net_doc_issued ?? row.ttl_rec ?? '')}</td>
                    <td className="py-1 text-right tabular-nums">{row.ttl_tax ? formatPaise(Math.round(Number(row.ttl_tax) * 100), { symbol: false }) : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {s.status === 'PROCEEDED' && !s.books_changed && !disagrees && can('gst.sign_off') && (
            <div className="grid gap-2 border-t border-border-strong pt-2">
              <p>Filing cannot be undone. The authorised signatory receives an OTP from the portal.</p>
              <div className="flex flex-wrap items-end gap-2">
                <Input aria-label="Signatory's PAN" placeholder="Signatory's PAN" className="w-40" value={pan} onChange={(e) => setPan(e.target.value.toUpperCase())} />
                <Button size="sm" variant="outline" disabled={pan.length !== 10 || step.isPending} onClick={() => run('evc', { pan }, 'OTP sent to the signatory')}>
                  Send the OTP
                </Button>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <Input aria-label="Filing OTP" placeholder="OTP" autoComplete="one-time-code" inputMode="numeric" className="w-28" value={otp} onChange={(e) => setOtp(e.target.value)} />
                <Input aria-label="Type the GSTIN to confirm" placeholder={`Type ${data.registration?.gstin} to confirm`} className="w-72" value={gstin} onChange={(e) => setGstin(e.target.value.toUpperCase())} />
                <Button
                  size="sm"
                  disabled={pan.length !== 10 || !otp || gstin !== data.registration?.gstin || step.isPending}
                  onClick={() => run('file', { pan, otp, gstin }, 'GSTR-1 filed')}
                >
                  {s.is_iff ? 'File the IFF' : 'File GSTR-1'}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}
