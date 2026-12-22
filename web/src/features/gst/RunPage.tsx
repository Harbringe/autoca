// One GSTIN's reconciliation for one month: the steps, the figures, and every invoice that needs a
// person. The report is the server's; nothing is recomputed here beyond adding the four tax heads of
// an invoice. A signed-off run is read-only.

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, Check, Download, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { toast } from '@/lib/toast'
import { errorTitle, isApiError, messageOf } from '@/api/errors'
import { clientDetail } from '@/api/queries/clients'
import { gstExport, gstRun, useGstActions } from '@/api/queries/gst'
import type { GstGstr3bLine, GstReport } from '@/api/types'
import { Confirm } from '@/components/ca/Confirm'
import { Money } from '@/components/ca/Money'
import { ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { saveFile } from '@/platform/download'
import { formatDateTime, plural } from '@/lib/format'
import { usePageTitle } from '@/lib/title'
import { cn } from '@/lib/utils'
import { useSession } from '@/session/session'
import { fromPurchase } from './billFromGst'
import { RowDialog, useCorrectBill, WHY_NOT } from './Correct'
import { DecisionDialog } from './DecisionDialog'
import { PortalFetch } from './PortalFetch'
import {
  coverName,
  currentStep,
  fileProblem,
  findRow,
  listFormats,
  matched,
  mayFinalise,
  PORTAL_FORMATS,
  REGISTER_FORMATS,
  signOffGate,
  stepsOf,
  type StepKey,
} from './logic'
import { ReconLines } from './ReconLines'

export function RunPage({ clientId, runId }: { clientId: string; runId: string }) {
  const { can, me } = useSession()
  const run = useQuery(gstRun(clientId, runId))
  const client = useQuery(clientDetail(clientId))
  const actions = useGstActions(clientId)
  const report = run.data
  usePageTitle(report ? `GST ${report.registration.gstin}, ${coverName(report.covers_from, report.covers_to)}` : 'GST reconciliation')

  const [deciding, setDeciding] = useState<string | null>(null)
  const [signing, setSigning] = useState(false)
  /** The line whose register row is being edited, by its match. */
  const [editing, setEditing] = useState<string | null>(null)
  const correct = useCorrectBill(clientId)
  // Files uploaded since the last match: the matches on screen do not include them yet.
  const [stale, setStale] = useState(false)
  // Files and matching are tucked away once there is a match to read.
  const [steps, setSteps] = useState(false)

  if (run.error) {
    return (
      <div className="grid gap-4">
        <BackLink clientId={clientId} />
        <ErrorState error={run.error} retry={() => void run.refetch()} />
      </div>
    )
  }
  if (!report) {
    return (
      <div className="grid gap-4">
        <BackLink clientId={clientId} />
        <Spinner label="Opening the reconciliation…" />
      </div>
    )
  }

  const signedOff = report.status === 'signed_off'
  const canPrepare = can('gst.prepare') && !signedOff
  // Until the client has loaded, its lead is unknown, so nobody is offered the sign-off button yet.
  const who = {
    permitted: can('gst.sign_off'),
    role: me?.role,
    membershipId: me?.membership_id,
    leadId: client.data ? (client.data.lead?.id ?? null) : 'unknown',
  }
  const gate = signOffGate(report, who)
  const canFinalise = mayFinalise(who)
  const found = deciding ? findRow(report, deciding) : undefined
  const wayOf = (match: string) => report.lines.find((l) => l.match === match)?.edit ?? null
  /** Both sides of a line's bill; the other line's where a GSTIN kept the two halves apart. */
  const sides = (match: string) => {
    const [row, twin] = [match, wayOf(match)?.twin].map((id) => (id ? findRow(report, id)?.row : undefined))
    return { book: row?.book ?? twin?.book ?? null, portal: row?.portal ?? twin?.portal ?? null }
  }
  const startEdit = (match: string) => {
    const [way, { book, portal }] = [wayOf(match), sides(match)]
    if (!way || !(book ?? portal)) return
    setDeciding(null)
    if (way.how === 'row' || way.how === 'add_row') setEditing(match)
    else correct.openBill(way, fromPurchase((portal ?? book)!, report.registration.gstin))
  }

  /** One side is in. When it completes the pair of a run never matched, match straight away; otherwise the person is asked to. */
  async function sourceIn(otherIsIn: boolean) {
    if (otherIsIn && !matched(report!)) await actions.match.mutateAsync(runId).catch((e) => toast.error(`Both files are in, but the match did not run. ${messageOf(e)}`))
    else setStale(true)
  }

  async function exportXlsx() {
    try {
      const { blob, filename } = await gstExport(clientId, runId)
      await saveFile(filename ?? `gst-reconciliation-${report!.period_start.slice(0, 7)}.xlsx`, blob)
    } catch (e) {
      toast.error(`Could not export the working paper. ${messageOf(e)}`)
    }
  }

  return (
    <div className="grid gap-6 [&>*]:min-w-0">
      <div className="grid gap-3">
        <BackLink clientId={clientId} />
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-xl font-semibold leading-7 text-heading">
              <span className="num">{report.registration.gstin}</span> <span className="font-normal text-muted-foreground">·</span> {coverName(report.covers_from, report.covers_to)}
            </h2>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              {signedOff ? (
                <Badge tone="done">Signed off {formatDateTime(report.signed_off_at).slice(0, 10)}</Badge>
              ) : (
                <Badge tone="neutral">Draft</Badge>
              )}
              <span>State code {report.registration.state_code}</span>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {matched(report) && (
              <Button variant="secondary" aria-expanded={steps || stale} onClick={() => setSteps((v) => !v)}>
                Files and matching
              </Button>
            )}
            <Button variant="secondary" onClick={() => void exportXlsx()} disabled={!matched(report)} title={matched(report) ? undefined : 'Run the match first'}>
              <Download /> Export to Excel
            </Button>
            {!signedOff && canFinalise && (
              <Button loading={actions.signOff.isPending} disabled={!gate.ok} title={gate.ok ? undefined : gate.reason} onClick={() => setSigning(true)}>
                Sign off run
              </Button>
            )}
          </div>
        </div>
        {signedOff && <p className="text-sm text-muted-foreground">This run is signed off, so it is read-only. Start a new run for another month.</p>}
        {!signedOff && matched(report) && (
          <p className="text-sm font-medium text-heading">{report.summary.unresolved > 0 ? `${report.summary.unresolved} to decide before sign-off` : 'Nothing left to decide'}</p>
        )}
        {matched(report) && !steps && !stale && report.register_note ? (
          <p role="status" className="text-[13px] text-warning">
            {report.register_note}
          </p>
        ) : null}
      </div>

      {(!matched(report) || steps || stale) && (
      <Steps
        clientId={clientId}
        onFetched={() => void sourceIn(report.has_register)}
        report={report}
        canPrepare={canPrepare}
        gate={gate}
        stale={stale}
        busy={{ match: actions.match.isPending, upload: actions.upload.isPending || actions.fromBooks.isPending }}
        onFromBooks={async () => {
          const loaded = await actions.fromBooks.mutateAsync(runId)
          await sourceIn(report.has_portal)
          return loaded
        }}
        onUpload={async (which, file) => {
          const loaded = await actions.upload.mutateAsync({ runId, which, file })
          await sourceIn(which === 'register' ? report.has_portal : report.has_register)
          return loaded
        }}
        onMatch={async () => {
          await actions.match.mutateAsync(runId)
          setStale(false)
        }}
      />
      )}

      {matched(report) ? (
        <ReconLines
          report={report}
          canPrepare={canPrepare}
          onOpen={setDeciding}
          editLabel={(l) => correct.label(l.edit)}
          onEdit={startEdit}
          onRemark={(match, note) => actions.decide.mutateAsync({ runId, match, kind: 'note', note })}
          table4={<Gstr3b lines={report.gstr3b} />}
        />
      ) : (
        <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
          {report.has_portal && !report.has_register
            ? 'GSTR-2B is in. Choose where the purchase register comes from, and the match runs.'
            : 'Bring in the purchase register and GSTR-2B. The summary and the invoices appear here.'}
        </p>
      )}

      {found && (
        <DecisionDialog
          key={found.row.id}
          group={found.group}
          row={found.row}
          canDecide={canPrepare}
          busy={actions.decide.isPending}
          onDecide={(kind, note) => actions.decide.mutateAsync({ runId, match: found.row.id, kind, note })}
          onClose={() => setDeciding(null)}
          edit={{ label: correct.label(wayOf(found.row.id)), why: WHY_NOT[wayOf(found.row.id)?.how ?? 'row'], start: () => startEdit(found.row.id) }}
        />
      )}
      {editing && wayOf(editing) && <RowDialog key={editing} clientId={clientId} way={wayOf(editing)!} {...sides(editing)} onClose={() => setEditing(null)} />}

      <Confirm
        open={signing}
        onOpenChange={setSigning}
        title={`Sign off ${coverName(report.covers_from, report.covers_to)} for ${report.registration.gstin}?`}
        confirmLabel="Sign off run"
        onConfirm={async () => {
          await actions.signOff.mutateAsync(runId)
          toast.success('Run signed off')
        }}
        blockedReason={gate.ok ? undefined : gate.reason}
      >
        <p>
          This locks the run. Uploads, the match and decisions cannot be changed afterwards. Eligible credit on this run is <Money paise={report.summary.eligible_paise} />.
        </p>
        <p>The working paper can still be exported.</p>
      </Confirm>
    </div>
  )
}

function BackLink({ clientId }: { clientId: string }) {
  return (
    <Link to={'/clients/$clientId/gst' as never} params={{ clientId } as never} search={{} as never} className="inline-flex w-fit items-center gap-1.5 text-sm text-link hover:underline">
      <ArrowLeft className="size-4" aria-hidden /> All runs for this client
    </Link>
  )
}

// --- steps ------------------------------------------------------------------

function InlineError({ error }: { error: unknown }) {
  const title = isApiError(error) ? errorTitle(error) : undefined
  return (
    <p role="alert" className="text-[13px] text-destructive">
      {title && <strong className="font-semibold">{title}. </strong>}
      {messageOf(error)}
    </p>
  )
}

function Steps({
  clientId,
  onFetched,
  report,
  canPrepare,
  gate,
  stale,
  busy,
  onUpload,
  onFromBooks,
  onMatch,
}: {
  clientId: string
  onFetched: () => void
  report: GstReport
  canPrepare: boolean
  gate: ReturnType<typeof signOffGate>
  stale: boolean
  busy: { match: boolean; upload: boolean }
  onUpload: (which: 'register' | 'portal', file: File) => Promise<{ rows: number }>
  onFromBooks: () => Promise<{ rows: number; unassigned: number }>
  onMatch: () => Promise<unknown>
}) {
  const steps = stepsOf(report)
  const current = currentStep(report)
  const [errors, setErrors] = useState<Partial<Record<StepKey, unknown>>>({})
  const [uploading, setUploading] = useState<'register' | 'portal' | null>(null)
  /** The step that is done and whose source is being changed; until then it only says what it has. */
  const [changing, setChanging] = useState<'register' | 'portal' | null>(null)
  const settled = (key: 'register' | 'portal') => changing !== key && (key === 'register' ? report.has_register : report.has_portal)
  const change = (key: 'register' | 'portal', what: string) => (
    <Button variant="ghost" size="sm" aria-label={`Change the ${what}`} onClick={() => setChanging(key)}>
      Change
    </Button>
  )
  const registerInput = useRef<HTMLInputElement>(null)
  const portalInput = useRef<HTMLInputElement>(null)

  const fail = (key: StepKey, error: unknown) => setErrors((prev) => ({ ...prev, [key]: error }))
  const clear = (key: StepKey) => setErrors((prev) => ({ ...prev, [key]: undefined }))

  async function picked(which: 'register' | 'portal', files: FileList | null, input: HTMLInputElement | null) {
    const file = files?.[0]
    if (input) input.value = '' // the same file can be chosen again after a fix
    const problem = fileProblem(file, which === 'register' ? REGISTER_FORMATS : PORTAL_FORMATS)
    if (problem) return fail(which, new Error(problem))
    clear(which)
    setUploading(which)
    try {
      const { rows } = await onUpload(which, file!)
      setChanging(null)
      toast.success(`${which === 'register' ? 'Purchase register' : 'GSTR-2B'} uploaded: ${plural(rows, 'invoice')}`)
    } catch (e) {
      fail(which, e)
    } finally {
      setUploading(null)
    }
  }

  async function fromBooks() {
    clear('register')
    setUploading('register')
    try {
      const loaded = await onFromBooks()
      setChanging(null)
      toast.success(
        loaded.unassigned > 0
          ? `Register taken from the books: ${plural(loaded.rows, 'bill')}. ${plural(loaded.unassigned, 'bill')} with no GSTIN of the client’s were left out.`
          : `Register taken from the books: ${plural(loaded.rows, 'bill')}.`,
      )
    } catch (e) {
      fail('register', e)
    } finally {
      setUploading(null)
    }
  }

  async function match() {
    clear('match')
    try {
      await onMatch()
      toast.success('Matched')
    } catch (e) {
      fail('match', e)
    }
  }

  const ready = report.has_register && report.has_portal
  const unresolved = report.summary.unresolved
  const prim = (key: StepKey) => (current === key ? 'primary' : 'secondary')

  return (
    <section aria-labelledby="gst-steps" className="rounded-lg border bg-card p-5">
      <h3 id="gst-steps" className="text-[15px] font-semibold text-heading">
        Steps
      </h3>
      <ol className="mt-3 grid gap-4">
        {steps.map((step, index) => (
          <li key={step.key} aria-current={current === step.key ? 'step' : undefined} className="grid gap-1.5 sm:grid-cols-[1.75rem_minmax(0,1fr)_auto] sm:items-start sm:gap-x-3">
            <span
              className={cn(
                'grid size-7 place-items-center rounded-full border text-[13px] font-semibold',
                step.done ? 'border-transparent bg-success-bg text-success' : current === step.key ? 'border-primary bg-primary text-primary-foreground' : 'text-muted-foreground',
              )}
              aria-hidden
            >
              {step.done ? <Check className="size-4" /> : index + 1}
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 text-sm font-medium text-heading">
                {step.label}
                <span className="sr-only">{step.done ? ', done' : current === step.key ? ', next' : ', not yet'}</span>
              </div>
              <p className="text-[13px] text-muted-foreground">
                {step.key === 'register' && (report.has_register ? (report.register_from_books ? `Taken from the books for ${coverName(report.covers_from, report.covers_to)}: ${plural(report.register_rows, 'bill')}.` : `Uploaded: ${plural(report.register_rows, 'bill')}.`) : `Your purchase register. Accepted: ${listFormats(REGISTER_FORMATS)}.`)}
                {step.key === 'portal' && (report.has_portal ? `${report.portal_fetched ? 'Fetched from the GST portal' : 'Uploaded'}: ${plural(report.portal_rows, 'invoice')}.` : `The return from the GST portal. Accepted: ${listFormats(PORTAL_FORMATS)}. A JSON file must be this GSTIN’s and this month’s.`)}
                {step.key === 'match' &&
                  (stale
                    ? 'A file was uploaded since the last match. Match again so the figures follow it.'
                    : step.done
                      ? 'Matched. Run it again after replacing a file; your decisions are kept.'
                      : ready
                        ? 'Compare the register with GSTR-2B, invoice by invoice.'
                        : report.has_portal ? 'Runs once the purchase register is in.' : report.has_register ? 'Runs once GSTR-2B is in.' : 'Needs both.')}
                {step.key === 'decide' &&
                  (!matched(report) ? 'Needs the match.' : unresolved > 0 ? `${plural(unresolved, 'difference')} to decide: accept, claim, disallow or decide later.` : 'Every difference has a decision.')}
                {step.key === 'sign_off' && (report.status === 'signed_off' ? 'Signed off.' : gate.ok ? 'Ready. A Senior CA or a firm administrator signs the run off.' : gate.reason)}
              </p>
              {step.key === 'register' && report.register_note ? (
                <p role="status" className="mt-1 text-[13px] text-warning">
                  {report.register_note}
                </p>
              ) : null}
              {errors[step.key] ? <InlineError error={errors[step.key]} /> : null}
            </div>
            <div className="flex flex-wrap gap-2 sm:max-w-md sm:justify-end">
              {step.key === 'register' && canPrepare && settled('register') && change('register', 'purchase register')}
              {step.key === 'register' && canPrepare && !settled('register') && (
                <>
                  <input ref={registerInput} type="file" className="sr-only" tabIndex={-1} aria-label="Purchase register file" accept={REGISTER_FORMATS.join(',')} onChange={(e) => void picked('register', e.target.files, e.target)} />
                  <Button variant={prim('register')} size="sm" loading={uploading === 'register'} disabled={busy.upload && uploading !== 'register'} onClick={() => registerInput.current?.click()}>
                    <Upload /> {report.has_register ? 'Replace register' : 'Upload register'}
                  </Button>
                  <Button variant="secondary" size="sm" loading={busy.upload} onClick={() => void fromBooks()}>
                    {report.register_from_books ? 'Reload from the books' : 'Use the books'}
                  </Button>
                </>
              )}
              {step.key === 'portal' && canPrepare && settled('portal') && change('portal', 'GSTR-2B')}
              {step.key === 'portal' && canPrepare && !settled('portal') && (
                <>
                  <input ref={portalInput} type="file" className="sr-only" tabIndex={-1} aria-label="GSTR-2B file" accept={PORTAL_FORMATS.join(',')} onChange={(e) => void picked('portal', e.target.files, e.target)} />
                  <Button variant={prim('portal')} size="sm" loading={uploading === 'portal'} disabled={busy.upload && uploading !== 'portal'} onClick={() => portalInput.current?.click()}>
                    <Upload /> {report.has_portal ? 'Replace GSTR-2B' : 'Upload GSTR-2B'}
                  </Button>
                  <PortalFetch clientId={clientId} report={report} variant="secondary" disabled={busy.upload} onFetched={() => { setChanging(null); onFetched() }} />
                </>
              )}
              {step.key === 'match' && canPrepare && (
                <Button variant={stale || current === 'match' ? 'primary' : 'secondary'} size="sm" loading={busy.match} disabled={!ready} onClick={() => void match()}>
                  {step.done ? 'Match again' : 'Match'}
                </Button>
              )}
            </div>
          </li>
        ))}
      </ol>
    </section>
  )
}

// --- GSTR-3B ----------------------------------------------------------------

function Gstr3b({ lines }: { lines: GstGstr3bLine[] }) {
  const columns: GridColumn<GstGstr3bLine>[] = [
    { key: 'code', header: 'Table', cell: (l) => <span className="num font-medium">{l.code}</span> },
    { key: 'label', header: 'Description', cell: (l) => <span className="block max-w-[44ch] truncate" title={l.label}>{l.label}</span> },
    { key: 'igst', header: 'IGST ₹', align: 'right', cell: (l) => <Money paise={l.igst_paise} symbol={false} dash /> },
    { key: 'cgst', header: 'CGST ₹', align: 'right', cell: (l) => <Money paise={l.cgst_paise} symbol={false} dash /> },
    { key: 'sgst', header: 'SGST ₹', align: 'right', cell: (l) => <Money paise={l.sgst_paise} symbol={false} dash /> },
    { key: 'cess', header: 'Cess ₹', align: 'right', priority: 2, cell: (l) => <Money paise={l.cess_paise} symbol={false} dash /> },
  ]
  return (
    <section aria-labelledby="gst-3b" className="grid gap-2">
      <div>
        <h3 id="gst-3b" className="text-[15px] font-semibold text-heading">
          GSTR-3B, Table 4
        </h3>
        <p className="text-[13px] text-muted-foreground">Indicative, not the return: what this reconciliation supports. Verify against your ledgers before filing.</p>
      </div>
      <GridTable id="gst-table4" section="gst" compact whole caption="GSTR-3B Table 4 as supported by this reconciliation, in rupees" columns={columns} rows={lines} rowKey={(l) => l.code} />
    </section>
  )
}
