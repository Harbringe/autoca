// A client's GST reconciliation: purchases (its GSTINs, its runs, and with ?run= one run) and sales (with ?sales= the year or a period).
// ?purchases=year is the whole year's purchases.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { toast } from '@/lib/toast'
import { isApiError, messageOf } from '@/api/errors'
import { gstRegistrations, gstRun, gstRuns, useGstActions } from '@/api/queries/gst'
import { Confirm } from '@/components/ca/Confirm'
import type { GstRegistration, GstRun } from '@/api/types'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { maskProblem } from '@/lib/masks'
import { cn } from '@/lib/utils'
import { usePageTitle } from '@/lib/title'
import { useSession } from '@/session/session'
import { EInvoicing } from './EInvoicing'
import { coverName, defaultPeriod, periodProblem, returnChoices } from './logic'
import { PurchaseYear } from './PurchaseYear'
import { RunPage } from './RunPage'
import { SalesPeriod } from './SalesPeriod'
import { SalesYear } from './SalesYear'

const TYPE_LABEL: Record<GstRegistration['registration_type'], string> = {
  regular: 'Regular',
  composition: 'Composition',
  other: 'Other',
}

const FILING_LABEL: Record<GstRegistration['filing_frequency'], string> = {
  monthly: 'Monthly',
  quarterly: 'Quarterly (QRMP)',
}

const FILING_OPTIONS = (Object.keys(FILING_LABEL) as GstRegistration['filing_frequency'][]).map((value) => (
  <option key={value} value={value}>
    {FILING_LABEL[value]}
  </option>
))

/** After a bill was corrected in the books: the reconciliation it came from takes its register from the books again and matches. */
function useRefreshed(clientId: string, refresh?: string) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { fromBooks, match } = useGstActions(clientId)
  const done = useRef('')
  useEffect(() => {
    // Forgotten only once the address has let go of it, so one correction is never brought up to date twice.
    if (!refresh) done.current = ''
    if (!refresh || done.current === refresh) return
    done.current = refresh
    void (async () => {
      try {
        // Only a register that is the books: one that was uploaded is never replaced from here.
        const now = await queryClient.fetchQuery({ ...gstRun(clientId, refresh), staleTime: 0 })
        if (now.register_from_books) {
          const { run } = await fromBooks.mutateAsync(refresh)
          if (run.has_portal) await match.mutateAsync(refresh)
          toast.success('Matched again with the corrected bill')
        }
      } catch (e) {
        toast.error(`The bill is saved, but the reconciliation was not brought up to date. ${messageOf(e)}`)
      }
      void navigate({ to: '/clients/$clientId/gst' as never, params: { clientId } as never, replace: true, search: ((prev: Record<string, unknown>) => ({ ...prev, refresh: undefined })) as never })
    })()
  }, [clientId, refresh, fromBooks, match, navigate, queryClient])
}

export function ClientGst({ clientId, runId, sales, purchases, registration, refresh }: { clientId: string; runId?: string; sales?: string; purchases?: 'year'; registration?: string; refresh?: string }) {
  usePageTitle('GST reconciliation')
  useRefreshed(clientId, refresh)
  if (runId) return <RunPage clientId={clientId} runId={runId} />
  if (sales && sales !== 'year' && registration) return <SalesPeriod key={`${registration}/${sales}`} clientId={clientId} registration={registration} month={sales} />
  const tab = (name: string, search: object, on: boolean) => (
    <Link
      to={'/clients/$clientId/gst' as never} params={{ clientId } as never} search={search as never} aria-current={on ? 'page' : undefined}
      className={cn('-mb-px inline-flex h-10 items-center border-b-2 px-3 text-sm font-medium', on ? 'border-primary text-heading' : 'border-transparent text-muted-foreground hover:text-foreground')}
    >
      {name}
    </Link>
  )
  return (
    <div className="grid gap-5 [&>*]:min-w-0">
      <nav aria-label="Reconciliations" className="no-print flex flex-wrap gap-1 border-b">
        {tab('Purchases (GSTR-2B)', {}, !sales && !purchases)}
        {tab('Purchases, full year', { purchases: 'year' }, !sales && !!purchases)}
        {tab('Sales (GSTR-1)', { sales: 'year' }, !!sales)}
      </nav>
      {sales ? <SalesYear clientId={clientId} registration={registration} /> : purchases ? <PurchaseYear key={registration} clientId={clientId} registration={registration} /> : <RunsAndRegistrations clientId={clientId} />}
    </div>
  )
}

function RunsAndRegistrations({ clientId }: { clientId: string }) {
  const { can } = useSession()
  const navigate = useNavigate()
  const registrations = useQuery(gstRegistrations(clientId))
  const runs = useQuery(gstRuns(clientId))
  const [adding, setAdding] = useState(false)
  const [starting, setStarting] = useState(false)
  const [removing, setRemoving] = useState<GstRegistration | null>(null)
  const [deleting, setDeleting] = useState<GstRun | null>(null)
  const { removeRegistration, deleteRun, setFilingFrequency } = useGstActions(clientId)
  const canPrepare = can('gst.prepare')
  const regs = registrations.data ?? []

  const open = (run: GstRun) => void navigate({ to: '/clients/$clientId/gst' as never, params: { clientId } as never, search: { run: run.id } as never })

  const regColumns: GridColumn<GstRegistration>[] = [
    { key: 'gstin', header: 'GSTIN', value: (r) => r.gstin, cell: (r) => <span className="num font-medium text-heading">{r.gstin}</span> },
    { key: 'state', header: 'State code', priority: 2, value: (r) => r.state_code, cell: (r) => <span className="num">{r.state_code}</span> },
    { key: 'type', header: 'Type', value: (r) => TYPE_LABEL[r.registration_type] },
    {
      key: 'filing',
      header: 'Files',
      value: (r) => FILING_LABEL[r.filing_frequency],
      cell: (r) =>
        canPrepare ? (
          <Select
            aria-label={`How often ${r.gstin} files`}
            className="h-8 w-auto"
            value={r.filing_frequency}
            disabled={setFilingFrequency.isPending}
            onChange={(e) => {
              const filing_frequency = e.target.value as GstRegistration['filing_frequency']
              setFilingFrequency.mutate(
                { id: r.id, filing_frequency },
                {
                  onSuccess: () =>
                    toast.success(filing_frequency === 'quarterly' ? `${r.gstin} files quarterly` : `${r.gstin} files monthly`, {
                      description:
                        filing_frequency === 'quarterly'
                          ? 'Runs are for the last month of each quarter and read the books for the whole quarter.'
                          : 'Runs are for one month each.',
                    }),
                  onError: (err) => toast.error(messageOf(err)),
                },
              )
            }}
          >
            {FILING_OPTIONS}
          </Select>
        ) : (
          FILING_LABEL[r.filing_frequency]
        ),
    },
    {
      key: 'remove',
      header: 'Actions',
      align: 'right',
      cell: (r) =>
        canPrepare ? (
          <Button variant="ghost" size="sm" aria-label={`Remove GSTIN ${r.gstin}`} onClick={() => setRemoving(r)}>
            <Trash2 /> Remove
          </Button>
        ) : null,
    },
  ]
  const runColumns: GridColumn<GstRun>[] = [
    { key: 'period', header: 'Return period', value: (r) => r.period_start, text: (r) => coverName(r.covers_from, r.covers_to), cell: (r) => <span className="font-medium text-heading">{coverName(r.covers_from, r.covers_to)}</span> },
    { key: 'gstin', header: 'GSTIN', value: (r) => r.gstin, cell: (r) => <span className="num">{r.gstin}</span> },
    {
      key: 'status',
      header: 'Status',
      value: (r) => (r.status === 'signed_off' ? 'Signed off' : 'Draft'),
      cell: (r) => (r.status === 'signed_off' ? <Badge tone="done">Signed off</Badge> : <Badge tone="neutral">Draft</Badge>),
    },
    {
      key: 'open',
      header: 'Actions',
      align: 'right',
      cell: (r) => (
        <div className="flex justify-end gap-1">
          {canPrepare && r.status !== 'signed_off' && (
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Delete ${coverName(r.covers_from, r.covers_to)} for ${r.gstin}`}
              onClick={(e) => {
                e.stopPropagation()
                setDeleting(r)
              }}
            >
              <Trash2 /> Delete
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            aria-label={`Open ${coverName(r.covers_from, r.covers_to)} for ${r.gstin}`}
            onClick={(e) => {
              e.stopPropagation()
              open(r)
            }}
          >
            Open
          </Button>
        </div>
      ),
    },
  ]

  return (
    <div className="grid gap-8 [&>*]:min-w-0">
      <section aria-labelledby="gst-regs" className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="gst-regs" className="text-[15px] font-semibold text-heading">
            GSTINs
          </h2>
          {canPrepare && regs.length > 0 && (
            <Button variant="secondary" size="sm" onClick={() => setAdding(true)}>
              <Plus /> Add a GSTIN
            </Button>
          )}
        </div>
        {registrations.error ? (
          <ErrorState error={registrations.error} retry={() => void registrations.refetch()} />
        ) : (
          <GridTable
            id="gstins"
            section="gst"
            compact whole
            caption="This client’s GSTINs"
            columns={regColumns}
            rows={registrations.data}
            loading={registrations.isLoading}
            rowKey={(r) => r.id}
            instead={
              <EmptyState
                title="No GSTIN yet"
                action={
                  canPrepare && (
                    <Button onClick={() => setAdding(true)}>
                      <Plus /> Add a GSTIN
                    </Button>
                  )
                }
              >
                Add the client’s GSTIN to start a reconciliation.{canPrepare ? '' : ' Your role can read this but not add one.'}
              </EmptyState>
            }
          />
        )}
      </section>

      {regs.length > 0 && <EInvoicing clientId={clientId} registrations={regs} />}

      <Confirm
        open={!!removing}
        onOpenChange={(next) => !next && setRemoving(null)}
        title={removing ? `Remove GSTIN ${removing.gstin}?` : ''}
        confirmLabel="Remove GSTIN"
        destructive
        onConfirm={async () => {
          if (!removing) return
          await removeRegistration.mutateAsync(removing.id)
          toast.success(`GSTIN ${removing.gstin} removed`, { description: 'Its reconciliations are kept and come back if you add it again.' })
        }}
      >
        <p>It leaves this client’s list, and its reconciliations are hidden with it.</p>
        <p>Nothing is erased: add the same GSTIN again and they return. A GSTIN with a signed-off reconciliation cannot be removed.</p>
      </Confirm>

      <Confirm
        open={!!deleting}
        onOpenChange={(next) => !next && setDeleting(null)}
        title={deleting ? `Delete ${coverName(deleting.covers_from, deleting.covers_to)} for ${deleting.gstin}?` : ''}
        confirmLabel="Delete run"
        destructive
        onConfirm={async () => {
          if (!deleting) return
          await deleteRun.mutateAsync(deleting.id)
          toast.success(`${coverName(deleting.covers_from, deleting.covers_to)} deleted`, { description: 'You can start that month again at any time.' })
        }}
      >
        <p>Its purchase register, GSTR-2B and matches are deleted, along with the files uploaded or fetched for it. This cannot be undone.</p>
        <p>A run with a recorded decision cannot be deleted, because decisions are kept for good.</p>
      </Confirm>

      {regs.length > 0 && (
        <section aria-labelledby="gst-runs" className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="gst-runs" className="text-[15px] font-semibold text-heading">
              Reconciliations
            </h2>
            {canPrepare && (
              <Button onClick={() => setStarting(true)}>
                <Plus /> New run
              </Button>
            )}
          </div>
          {runs.error ? (
            <ErrorState error={runs.error} retry={() => void runs.refetch()} />
          ) : (
            <GridTable
              id="gst-runs"
              section="gst"
              exportName="GST runs"
              caption="GST reconciliation runs"
              columns={runColumns}
              rows={runs.data}
              loading={runs.isLoading}
              rowKey={(r) => r.id}
              onOpen={open}
              defaultSort={{ key: 'period', dir: 'desc' }}
              instead={
                <EmptyState
                  title="No reconciliation yet"
                  action={
                    canPrepare && (
                      <Button onClick={() => setStarting(true)}>
                        <Plus /> New run
                      </Button>
                    )
                  }
                >
                  A run compares one month’s purchase register with that month’s GSTR-2B.
                </EmptyState>
              }
            />
          )}
        </section>
      )}

      {adding && <AddGstinDialog clientId={clientId} onClose={() => setAdding(false)} />}
      {starting && <NewRunDialog clientId={clientId} registrations={regs} onClose={() => setStarting(false)} />}
    </div>
  )
}

// --- add a GSTIN ------------------------------------------------------------

export function AddGstinDialog({ clientId, onClose, onAdded, initialGstin = '' }: { clientId: string; onClose: () => void; onAdded?: (gstin: string) => void; initialGstin?: string }) {
  const { addRegistration } = useGstActions(clientId)
  const [gstin, setGstin] = useState(initialGstin)
  const [type, setType] = useState<GstRegistration['registration_type']>('regular')
  const [filing, setFiling] = useState<GstRegistration['filing_frequency']>('monthly')
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    const local = !gstin ? 'Enter the 15-character GSTIN.' : maskProblem('gstin', gstin)
    if (local) return setError(local)
    setError(null)
    try {
      await addRegistration.mutateAsync({ gstin, registration_type: type, filing_frequency: filing })
      toast.success(`GSTIN ${gstin} added`)
      onAdded?.(gstin)
      onClose()
    } catch (err) {
      // A bad checksum is a 400 naming the field; "already registered" is a 409 with only a sentence.
      setError(isApiError(err) ? (err.field('gstin') ?? err.message) : messageOf(err))
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && !addRegistration.isPending && onClose()}>
      <DialogContent aria-describedby="add-gstin-hint">
        <form onSubmit={(e) => void submit(e)} noValidate className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Add a GSTIN</DialogTitle>
            <DialogDescription id="add-gstin-hint">The state is read from the first two digits. The server checks the GSTIN’s check character.</DialogDescription>
          </DialogHeader>
          <Field label="GSTIN" mask="gstin" error={error ?? undefined} hint="15 characters, for example 27AABCA1234F1Z5.">
            {(props, mask) => (
              <Input {...props} {...mask} autoFocus value={gstin} onChange={(e) => setGstin(e.target.value.toUpperCase())} autoComplete="off" spellCheck={false} className="num" />
            )}
          </Field>
          <Field label="Registration type">
            {(props) => (
              <Select {...props} value={type} onChange={(e) => setType(e.target.value as typeof type)}>
                <option value="regular">Regular</option>
                <option value="composition">Composition</option>
                <option value="other">Other</option>
              </Select>
            )}
          </Field>
          <Field label="Files returns" hint="Quarterly (QRMP) filers get GSTR-2B once a quarter, covering all three months.">
            {(props) => (
              <Select {...props} value={filing} onChange={(e) => setFiling(e.target.value as typeof filing)}>
                {FILING_OPTIONS}
              </Select>
            )}
          </Field>
          <DialogFooter>
            <Button variant="ghost" onClick={onClose} disabled={addRegistration.isPending}>
              Cancel
            </Button>
            <Button type="submit" loading={addRegistration.isPending}>
              Add GSTIN
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

// --- new run ----------------------------------------------------------------

function NewRunDialog({ clientId, registrations, onClose }: { clientId: string; registrations: GstRegistration[]; onClose: () => void }) {
  const { newRun } = useGstActions(clientId)
  const navigate = useNavigate()
  const [registration, setRegistration] = useState(registrations[0]?.id ?? '')
  const quarterly = registrations.find((r) => r.id === registration)?.filing_frequency === 'quarterly'
  const months = returnChoices(new Date(), quarterly)
  const [chosen, setPeriod] = useState(() => defaultPeriod(new Date()))
  // A quarterly GSTIN has only quarter-end months; a month it does not have falls back to its latest quarter.
  const period = months.some((m) => m.value === chosen) ? chosen : (months[0]?.value ?? chosen)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    const problem = !registration ? 'Choose the GSTIN.' : periodProblem(period, new Date())
    if (problem) return setError(problem)
    setError(null)
    try {
      const report = await newRun.mutateAsync({ registration, period })
      onClose()
      await navigate({ to: '/clients/$clientId/gst' as never, params: { clientId } as never, search: { run: report.id } as never })
    } catch (err) {
      setError(messageOf(err))
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && !newRun.isPending && onClose()}>
      <DialogContent aria-describedby="new-run-hint">
        <form onSubmit={(e) => void submit(e)} noValidate className="grid gap-4">
          <DialogHeader>
            <DialogTitle>New run</DialogTitle>
            <DialogDescription id="new-run-hint">
              One GSTIN and one return period. If it already exists you are taken to it.
              {quarterly && ' This GSTIN files quarterly: its GSTR-2B and the books are read for the whole quarter.'}
            </DialogDescription>
          </DialogHeader>
          <Field label="GSTIN">
            {(props) => (
              <Select {...props} value={registration} onChange={(e) => setRegistration(e.target.value)} autoFocus>
                {registrations.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.gstin}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={quarterly ? 'Return quarter' : 'Return month'} error={error ?? undefined}>
            {(props) => (
              <Select {...props} value={period} onChange={(e) => setPeriod(e.target.value)}>
                {months.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <DialogFooter>
            <Button variant="ghost" onClick={onClose} disabled={newRun.isPending}>
              Cancel
            </Button>
            <Button type="submit" loading={newRun.isPending}>
              Start run
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
