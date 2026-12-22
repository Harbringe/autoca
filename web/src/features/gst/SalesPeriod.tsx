// One return period's sales: what matched, what did not, why, and what a person decided. A signed-off period is read-only.

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, CloudDownload, Download } from 'lucide-react'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { clientDetail } from '@/api/queries/clients'
import { gstRegistrations } from '@/api/queries/gst'
import { salesExport, salesRecon, useSalesActions, type SalesLine, type SalesRecon } from '@/api/queries/gstSales'
import { Confirm } from '@/components/ca/Confirm'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { Money } from '@/components/ca/Money'
import { ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { formatDate, formatDateTime } from '@/lib/format'
import { usePageTitle } from '@/lib/title'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { saveFile } from '@/platform/download'
import { useSession } from '@/session/session'
import { mayFinalise, periodName } from './logic'
import { Gstr1aCard } from './Gstr1aCard'
import { SignIn } from './PortalFetch'
import { DECISION, periodLabel, STATUS_LABEL, STATUS_TONE, taxOf, type SalesStatus } from './sales'
import { fromSale } from './billFromGst'
import { useCorrectBill } from './Correct'
import { SalesDecision } from './SalesDecision'

type Gstr3bRow = SalesRecon['gstr3b'][number]

export function SalesPeriod({ clientId, registration, month }: { clientId: string; registration: string; month: string }) {
  const { can, me } = useSession()
  const found = useQuery(salesRecon(clientId, registration, month))
  const client = useQuery(clientDetail(clientId))
  const reg = useQuery(gstRegistrations(clientId)).data?.find((r) => r.id === registration)
  const actions = useSalesActions(clientId, registration)
  const [status, setStatus] = useState<SalesStatus | 'all'>('all')
  const [deciding, setDeciding] = useState<string | null>(null)
  const [signing, setSigning] = useState(false)
  const correct = useCorrectBill(clientId)
  const [signingIn, setSigningIn] = useState(false)
  const [error, setError] = useState('')
  usePageTitle(`Sales reconciliation, ${periodName(month)}`)

  const back = (
    <Link to={'/clients/$clientId/gst' as never} params={{ clientId } as never} search={{ sales: 'year', gstin: registration } as never} className="inline-flex w-fit items-center gap-1.5 text-sm text-link hover:underline">
      <ArrowLeft className="size-4" aria-hidden /> All periods
    </Link>
  )
  async function fetchNow() {
    setError('')
    try {
      await actions.fetch.mutateAsync(month)
      toast.success('Fetched from the GST portal')
    } catch (e) {
      setError(messageOf(e))
    }
  }
  const start = () => (reg?.portal_connected ? void fetchNow() : setSigningIn(true))
  const signIn = signingIn && reg && (
    <SignIn
      clientId={clientId} registrationId={reg.id} gstin={reg.gstin} username={reg.portal_username} onClose={() => setSigningIn(false)}
      onConnected={() => {
        setSigningIn(false)
        void fetchNow()
      }}
    />
  )
  const problem = error && (
    <p role="alert" className="text-sm text-destructive">
      {error}
    </p>
  )

  if (!found.data) {
    return (
      <div className="grid gap-4">
        {back}
        {found.error ? <ErrorState error={found.error} retry={() => void found.refetch()} /> : <Spinner label="Opening the reconciliation…" />}
      </div>
    )
  }
  if (!found.data.fetched) {
    return (
      <div className="grid gap-4">
        {back}
        <h2 className="text-xl font-semibold text-heading">{periodName(month)}</h2>
        <p>This period’s returns have not been fetched from the GST portal yet. Fetching only reads them.</p>
        {can('gst.prepare') && (
          <Button className="w-fit" loading={actions.fetch.isPending} onClick={start}>
            <CloudDownload /> Fetch from the GST portal
          </Button>
        )}
        {problem}
        {signIn}
      </div>
    )
  }

  const data = found.data as SalesRecon
  const signedOff = data.status === 'signed_off'
  const canPrepare = can('gst.prepare') && !signedOff
  // Until the client has loaded, its lead is unknown, so nobody is offered the sign-off yet.
  const leadId = client.data ? (client.data.lead?.id ?? null) : 'unknown'
  const canFinalise = !signedOff && mayFinalise({ permitted: can('gst.sign_off'), role: me?.role, membershipId: me?.membership_id, leadId })
  const blocked = !data.filed ? 'The GSTR-1 is not filed yet.' : data.undecided > 0 ? `${data.undecided} still to decide.` : ''
  const ours = data.source === 'file' ? 'Tally file' : 'Books'
  const of = (group: SalesLine['group']) => data.lines.filter((l) => l.group === group)
  const documents = of('document')
  const line = data.lines.find((l) => l.id === deciding)
  const startEdit = (l: SalesLine) => l.edit && correct.openBill(l.edit, fromSale((l.portal ?? l.ours)!, l.party, l.what.startsWith('Credit note'), data.registration.gstin))

  async function exportXlsx() {
    try {
      const { blob, filename } = await salesExport(clientId, registration, month)
      await saveFile(filename ?? `gstr1-reconciliation-${month}.xlsx`, blob)
    } catch (e) {
      toast.error(`Could not export. ${messageOf(e)}`)
    }
  }

  return (
    <div className="grid gap-6 [&>*]:min-w-0">
      <div className="grid gap-3">
        {back}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-xl font-semibold leading-7 text-heading">
              <span className="num">{data.registration.gstin}</span> <span className="font-normal text-muted-foreground">·</span> {periodLabel(data.covers)}
            </h2>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              {signedOff ? <Badge tone="done">Signed off {formatDate(data.signed_off_at)}</Badge> : <Badge tone="neutral">Draft</Badge>}
              <span>{data.filed ? `GSTR-1 filed${data.filed.filed_on ? ` ${formatDate(data.filed.filed_on)}` : ''}, acknowledgement ${data.filed.ack_num}` : 'GSTR-1 not filed'}</span>
              <span>· {data.gstr3b_unread ? 'GSTR-3B not read' : data.filed_3b ? `GSTR-3B filed${data.filed_3b.filed_on ? ` ${formatDate(data.filed_3b.filed_on)}` : ''}` : 'GSTR-3B not filed'}</span>
              <span>· fetched {formatDateTime(data.fetched_at)}</span>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {canPrepare && (
              <Button variant="secondary" loading={actions.fetch.isPending} onClick={start}>
                <CloudDownload /> Fetch again
              </Button>
            )}
            <Button variant="secondary" onClick={() => void exportXlsx()}>
              <Download /> Export to Excel
            </Button>
            {canFinalise && (
              <Button disabled={blocked !== ''} title={blocked || undefined} onClick={() => setSigning(true)}>
                Sign off
              </Button>
            )}
          </div>
        </div>
        {problem}
        {!signedOff && <p className="text-sm font-medium text-heading">{data.undecided > 0 ? `${data.undecided} to decide before sign-off` : 'Nothing left to decide'}</p>}
        {signedOff && data.changed_since_sign_off && (
          <p role="status" className="text-sm text-warning">
            The books have changed since this was signed off. What is shown is what was signed.
          </p>
        )}
        {data.remarks.length > 0 && (
          <ul className="grid gap-1 text-sm text-muted-foreground" aria-label="About this return">
            {data.remarks.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        )}
      </div>

      <section className="grid gap-2" aria-label="Invoices and notes">
        <h3 className="text-[15px] font-semibold text-heading">Invoices and notes</h3>
        <div className="no-print flex flex-wrap gap-1.5" role="group" aria-label="Filter by status">
          {(['all', ...(Object.keys(STATUS_LABEL) as SalesStatus[]).filter((s) => documents.some((l) => l.status === s))] as const).map((s) => (
            <button
              key={s} type="button" aria-pressed={status === s} onClick={() => setStatus(s)}
              className={cn('inline-flex h-8 items-center gap-1.5 rounded-md border bg-card px-2.5 text-[13px] hover:bg-hover', status === s && 'border-primary font-semibold')}
            >
              {s === 'all' ? 'All' : STATUS_LABEL[s]}
              <span className="num text-muted-foreground">{s === 'all' ? documents.length : documents.filter((l) => l.status === s).length}</span>
            </button>
          ))}
        </div>
        <Lines id="gst-sales-lines" caption="Invoices and notes" rows={documents.filter((l) => status === 'all' || l.status === status)} ours={ours} canPrepare={canPrepare} editLabel={(l) => correct.label(l.edit)} onEdit={startEdit} onOpen={setDeciding} resetKey={status} empty="No invoices or notes in this period." />
      </section>

      {of('total').length > 0 && (
        <section className="grid gap-2" aria-label="Sales reported as totals">
          <h3 className="text-[15px] font-semibold text-heading">Sales reported as totals</h3>
          <Lines id="gst-sales-totals" caption="Sales reported as totals" rows={of('total')} ours={ours} canPrepare={canPrepare} onOpen={setDeciding} />
        </section>
      )}

      <section className="grid gap-2" aria-label="GSTR-3B">
        <h3 className="text-[15px] font-semibold text-heading">GSTR-3B, table 3.1</h3>
        <ThreeB rows={data.gstr3b} basis={data.gstr3b_basis} unread={data.gstr3b_unread} />
        {of('gstr3b').some((l) => l.status !== 'matched') && (
          <Lines id="gst-sales-3b" caption="Where the GSTR-3B differs from the GSTR-1" rows={of('gstr3b').filter((l) => l.status !== 'matched')} ours="By the GSTR-1" theirs="GSTR-3B" canPrepare={canPrepare} onOpen={setDeciding} />
        )}
      </section>

      {!signedOff && data.filed && !data.filed_3b && !data.gstr3b_unread && <Gstr1aCard clientId={clientId} registration={registration} month={month} />}

      {of('info').length > 0 && <Information rows={of('info')} ours={ours} />}

      {line && (
        <SalesDecision
          key={line.id} line={line} ours={line.group === 'gstr3b' ? 'By the GSTR-1' : ours} theirs={line.group === 'gstr3b' ? 'GSTR-3B' : 'Portal'} canDecide={canPrepare} busy={actions.decide.isPending} editLabel={correct.label(line.edit)} onEdit={() => startEdit(line)}
          onDecide={(kind, note) => actions.decide.mutateAsync({ month, line: line.id, kind, note })} onClose={() => setDeciding(null)}
        />
      )}
      <Confirm
        open={signing} onOpenChange={setSigning} title={`Sign off sales for ${periodLabel(data.covers)}?`} confirmLabel="Sign off"
        onConfirm={async () => {
          await actions.signOff.mutateAsync(month)
          toast.success('Signed off')
        }}
      >
        <p>This keeps both sides as they are now. The period cannot be fetched again or decided on afterwards.</p>
        <p>It can still be exported, and you are told if the books change later.</p>
      </Confirm>
      {signIn}
    </div>
  )
}

function Side({ side }: { side: SalesLine['ours'] }) {
  if (!side) return <span className="text-faint">–</span>
  return (
    <span className="grid justify-items-end leading-tight">
      <Money paise={taxOf(side)} symbol={false} />
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        on <Money paise={side.taxable} symbol={false} />
      </span>
    </span>
  )
}

function Lines({ id, caption, rows, ours, theirs = 'Portal', canPrepare, editLabel, onEdit, onOpen, resetKey, empty }: {
  id: string
  caption: string
  rows: SalesLine[]
  ours: string
  theirs?: string
  canPrepare: boolean
  editLabel?: (l: SalesLine) => string
  onEdit?: (l: SalesLine) => void
  onOpen: (id: string) => void
  resetKey?: string
  empty?: string
}) {
  const gap = (l: SalesLine) => (taxOf(l.portal) ?? 0) - (taxOf(l.ours) ?? 0)
  const date = (side: SalesLine['ours']) => (side?.date ? formatDate(side.date) : '')
  const about = (l: SalesLine) => [l.party, (l.portal ?? l.ours)?.gstin, date(l.ours ?? l.portal)].filter(Boolean).join(' · ')
  const columns: GridColumn<SalesLine>[] = [
    {
      key: 'status', header: 'Status', value: (l) => STATUS_LABEL[l.status],
      cell: (l) => (
        <span className="grid w-[9.5rem] justify-items-start gap-1 whitespace-normal py-1">
          <span className={cn('font-semibold', STATUS_TONE[l.status])}>{STATUS_LABEL[l.status]}</span>
          {l.decision && <Badge className="h-auto py-0.5 whitespace-normal" tone={l.needs_decision ? 'attention' : 'done'}>{DECISION[l.decision.kind].label}</Badge>}
          {l.needs_decision && !l.decision && (canPrepare ? (
            <Button size="sm" variant="secondary" aria-label={`Decide on ${l.what}`} onClick={(e) => { e.stopPropagation(); onOpen(l.id) }}>
              Decide
            </Button>
          ) : (
            <Badge tone="attention">To decide</Badge>
          ))}
          {editLabel?.(l) && (
            <Button size="sm" variant="secondary" aria-label={`${editLabel(l)}: ${l.what}`} onClick={(e) => { e.stopPropagation(); onEdit?.(l) }}>
              {editLabel(l)}
            </Button>
          )}
        </span>
      ),
    },
    {
      key: 'what', header: 'What', optional: false, value: (l) => l.what, text: (l) => [l.what, about(l)].join(' '),
      cell: (l) => (
        <span className="block max-w-[20rem] whitespace-normal">
          <span className="block font-medium text-heading">{l.what}</span>
          <span className="block text-xs text-muted-foreground">{about(l)}{l.einvoice ? ' · E-invoice' : ''}</span>
        </span>
      ),
    },
    { key: 'portal', header: `${theirs} GST ₹`, align: 'right', value: (l) => taxOf(l.portal), cell: (l) => <Side side={l.portal} /> },
    { key: 'ours', header: `${ours} GST ₹`, align: 'right', value: (l) => taxOf(l.ours), cell: (l) => <Side side={l.ours} /> },
    { key: 'gap', header: 'Difference ₹', align: 'right', priority: 2, value: gap, cell: (l) => <Money paise={gap(l)} symbol={false} dash /> },
    {
      key: 'why', header: 'Remarks', priority: 2, text: (l) => [...l.differences, l.cause, l.decision?.note, l.remark].join(' '),
      cell: (l) => (
        <span className="grid w-[18rem] gap-0.5 whitespace-normal py-1 text-[13px] 2xl:w-[28rem]">
          {l.decision_stale && <span className="text-warning">The figures have changed since this was decided.</span>}
          {[...l.differences, l.cause].filter(Boolean).map((text) => (
            <span key={text}>{text}</span>
          ))}
          {l.decision?.note && <span className="text-muted-foreground">“{l.decision.note}”</span>}
          {l.remark && <span className="text-muted-foreground">“{l.remark}”</span>}
        </span>
      ),
    },
  ]
  return <GridTable id={id} section="gst" exportName={caption} caption={caption} columns={columns} rows={rows} rowKey={(l) => l.id} onOpen={(l) => onOpen(l.id)} resetKey={resetKey} empty={empty} compact={id !== 'gst-sales-lines'} whole={id !== 'gst-sales-lines'} />
}

const THREE_B = [['taxable', 'Value'], ['igst', 'IGST'], ['cgst', 'CGST'], ['sgst', 'SGST'], ['cess', 'Cess']] as const

function ThreeB({ rows, basis, unread }: { rows: Gstr3bRow[]; basis: SalesRecon['gstr3b_basis']; unread: boolean }) {
  const cells = rows.flatMap((r) => THREE_B.map(([head, name]) => ({ id: `${r.code}-${head}`, row: r.label, name, books: r.books[head], gstr1: r.gstr1[head], filed: r.filed ? r.filed[head] : null })))
  const shown = cells.filter((c) => c.books || c.gstr1 || c.filed)
  if (shown.length === 0) return <p className="text-sm text-muted-foreground">Nothing in table 3.1 for this period.</p>
  return (
    <>
      <GridTable
        id="gst-sales-3b-table" section="gst" compact whole unsorted caption="GSTR-3B table 3.1: books, GSTR-1 and as filed" rows={shown} rowKey={(c) => c.id}
        columns={[
          { key: 'row', header: 'Row', cell: (c) => c.row },
          { key: 'name', header: 'Amount', cell: (c) => c.name },
          { key: 'books', header: 'Books ₹', align: 'right', cell: (c) => <Money paise={c.books} symbol={false} dash /> },
          { key: 'gstr1', header: 'By the GSTR-1 ₹', align: 'right', cell: (c) => <Money paise={c.gstr1} symbol={false} dash /> },
          { key: 'filed', header: 'GSTR-3B filed ₹', align: 'right', cell: (c) => (c.filed === null ? <span className="text-muted-foreground">{unread ? 'Not read' : 'Not filed'}</span> : <Money paise={c.filed} symbol={false} dash />) },
        ]}
      />
      <p className="text-xs text-muted-foreground">
        {basis === 'portal' ? '“By the GSTR-1” is the portal’s own working, amendments included.' : '“By the GSTR-1” is its tables added up.'}
      </p>
    </>
  )
}

function Information({ rows, ours }: { rows: SalesLine[]; ours: string }) {
  const [open, setOpen] = useState(false)
  const off = rows.filter((l) => l.status === 'differs').length
  const figure = (side: SalesLine['ours']) => (!side ? <span className="text-faint">–</span> : side.count !== undefined ? <span className="num">{side.count}</span> : <Money paise={side.taxable} symbol={false} dash />)
  return (
    <section className="grid gap-2" aria-label="For information">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="text-[15px] font-semibold text-heading">HSN summary, documents issued and other tables</h3>
        <Button size="sm" variant="secondary" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? 'Hide' : 'Show'}
        </Button>
      </div>
      <p className="text-sm text-muted-foreground">{off > 0 ? `${off} differ. ` : ''}For information: they need no decision.</p>
      {open && (
        <GridTable
          id="gst-sales-info" section="gst" compact whole unsorted caption="HSN summary, documents issued and other tables" rows={rows} rowKey={(l) => l.id}
          columns={[
            { key: 'status', header: 'Status', cell: (l) => <span className={cn('font-semibold', STATUS_TONE[l.status])}>{STATUS_LABEL[l.status]}</span> },
            { key: 'what', header: 'What', cell: (l) => l.what },
            { key: 'portal', header: 'Portal', align: 'right', cell: (l) => figure(l.portal) },
            { key: 'ours', header: ours, align: 'right', cell: (l) => figure(l.ours) },
          ]}
        />
      )}
    </section>
  )
}
