// A GSTIN's purchases for a whole financial year against GSTR-2B, for the audit: fetch every month in one go, see each month's
// difference and what it is made of, and work through what is still open. The months' own reconciliations are only read.

import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { CloudDownload, Download, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { isApiError, messageOf } from '@/api/errors'
import { gstRegistrations } from '@/api/queries/gst'
import { purchaseYear, purchaseYearExport, useFetchPeriod, type PurchaseYearLine, type PurchaseYearPeriod, type PurchaseYearTotal } from '@/api/queries/gstPurchaseYear'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { Money } from '@/components/ca/Money'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { useFy } from '@/features/shell/useFy'
import { formatDate, formatPaise, fyLabel, plural } from '@/lib/format'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { saveFile } from '@/platform/download'
import { useSession } from '@/session/session'
import { periodName } from './logic'
import { fromPurchase } from './billFromGst'
import { RowDialog, useCorrectBill } from './Correct'
import { SignIn } from './PortalFetch'
import { periodLabel } from './sales'

type View = 'open' | 'all' | PurchaseYearTotal['status']

const amount = (paise: number | null | undefined) => (paise == null ? <span className="text-faint">–</span> : <Money paise={paise} symbol={false} />)
const text = (paise: number | null | undefined) => (paise == null ? '' : formatPaise(paise, { symbol: false }))

export function PurchaseYear({ clientId, registration: asked }: { clientId: string; registration?: string }) {
  const { can } = useSession()
  const { fy } = useFy()
  const navigate = useNavigate()
  const registrations = useQuery(gstRegistrations(clientId))
  const regs = registrations.data ?? []
  const reg = regs.find((r) => r.id === asked) ?? regs[0]
  const year = useQuery(purchaseYear(clientId, reg?.id ?? '', fy))
  const { fetch, refresh } = useFetchPeriod(clientId, reg?.id ?? '')
  /** Return periods still to be fetched, the first being the one under way. */
  const [queue, setQueue] = useState<string[]>([])
  /** Fetched since the year was last read, so a row says so at once. */
  const [arrived, setArrived] = useState<string[]>([])
  const [failed, setFailed] = useState<Record<string, string>>({})
  const [stopped, setStopped] = useState('')
  const [waiting, setWaiting] = useState<string[] | null>(null)
  const [view, setView] = useState<View>('open')
  const [editing, setEditing] = useState<PurchaseYearLine['edit']>(null)
  const correct = useCorrectBill(clientId)
  const startEdit = ({ edit }: PurchaseYearLine) => {
    if (!edit) return
    if (edit.how === 'row' || edit.how === 'add_row') setEditing(edit)
    else correct.openBill(edit, fromPurchase((edit.portal ?? edit.book)!, reg?.gstin ?? ''))
  }

  const go = (search: Record<string, unknown>) =>
    void navigate({ to: '/clients/$clientId/gst' as never, params: { clientId } as never, search: ((prev: Record<string, unknown>) => ({ ...prev, ...search })) as never })

  /** One after another. A month the portal refuses is noted on its row and the rest go on; only what stops every month ends it. */
  async function run(months: string[]) {
    setStopped('')
    setFailed((was) => Object.fromEntries(Object.entries(was).filter(([m]) => !months.includes(m))))
    let done = 0
    for (const [i, month] of months.entries()) {
      setQueue(months.slice(i))
      try {
        await fetch.mutateAsync(month)
        done += 1
        setArrived((was) => [...was, month])
      } catch (e) {
        if (!isApiError(e) || e.code === 'gst_portal_sign_in' || e.status === 429 || e.status === 401 || e.status === 403) {
          setStopped(`${done > 0 ? `${plural(done, 'return period')} fetched, then: ` : ''}${messageOf(e)}`)
          break
        }
        setFailed((was) => ({ ...was, [month]: messageOf(e) }))
      }
    }
    await refresh()
    setQueue([])
    setArrived([])
    if (done > 0) toast.success(`${plural(done, 'return period')} fetched from the GST portal`)
  }
  // Signed in: fetch now. Otherwise ask for the OTP first, and fetch once connected.
  const start = (months: string[]) => (reg?.portal_connected ? void run(months) : setWaiting(months))

  async function exportYear() {
    try {
      const { blob, filename } = await purchaseYearExport(clientId, reg!.id, fy)
      await saveFile(filename ?? `gstr2b-reconciliation-FY${fy}.xlsx`, blob)
    } catch (e) {
      toast.error(`Could not export. ${messageOf(e)}`)
    }
  }

  if (registrations.error && !registrations.data) return <ErrorState error={registrations.error} retry={() => void registrations.refetch()} />
  if (registrations.data && !reg) return <EmptyState title="No GSTIN yet">Add the client’s GSTIN under Purchases (GSTR-2B), then come back.</EmptyState>

  const data = year.data
  const periods = data?.periods
  const canPrepare = can('gst.prepare')
  const busy = queue.length > 0
  const toFetch = (periods ?? []).filter((p) => !p.fetched && p.ready).map((p) => p.month)
  const anyFetched = !!periods?.some((p) => p.fetched)
  const lines = (data?.lines ?? []).filter((x) => (view === 'open' ? x.open : view === 'all' || x.status === view))
  const openCount = (data?.lines ?? []).filter((x) => x.open).length
  const labels = Object.fromEntries((data?.totals ?? []).map((t) => [t.status, t.label]))

  const state = (p: PurchaseYearPeriod) => (p.signed_off ? 'Signed off' : p.fetched || arrived.includes(p.month) ? 'Fetched' : failed[p.month] ? 'Failed' : p.ready ? 'Not fetched' : 'Not made yet')
  // With a month missing the year has no difference yet: only the fetched months do.
  const sum = (rows: PurchaseYearPeriod[], of: (p: PurchaseYearPeriod) => number | null) =>
    amount(rows.reduce<number | null>((total, p) => (total === null || of(p) === null ? null : total + (of(p) ?? 0)), 0))
  // Until a month's GSTR-2B is here there is nothing to compare its books with, so it has no difference rather than all of it.
  const known = (p: PurchaseYearPeriod, value: number) => (p.fetched ? value : null)
  const difference = (p: PurchaseYearPeriod) => known(p, (p.books?.tax ?? 0) - (p.portal?.tax ?? 0))
  const periodColumns: GridColumn<PurchaseYearPeriod>[] = [
    {
      key: 'period', header: 'Return period', optional: false, value: (p) => p.month, text: (p) => periodLabel(p.covers), total: () => 'Year',
      cell: (p) => (
        <span className="grid leading-tight">
          <span className="font-medium text-heading">{periodLabel(p.covers)}</span>
          {p.after_year && <span className="text-xs text-muted-foreground">for this year’s bills reported late</span>}
          {p.source === 'file' && <span className="text-xs text-muted-foreground">from the uploaded register</span>}
        </span>
      ),
    },
    {
      key: 'status', header: 'GSTR-2B', value: state,
      cell: (p) =>
        queue[0] === p.month ? (
          <span role="status">Fetching…</span>
        ) : queue.includes(p.month) ? (
          <span className="text-muted-foreground">Waiting</span>
        ) : (
          <span className="grid justify-items-start gap-0.5">
            <Badge tone={p.fetched || arrived.includes(p.month) ? 'done' : failed[p.month] ? 'danger' : 'neutral'}>{state(p)}</Badge>
            {failed[p.month] && <span className="max-w-72 whitespace-normal text-xs text-destructive">{failed[p.month]}</span>}
          </span>
        ),
    },
    { key: 'books', header: 'Books GST ₹', align: 'right', value: (p) => p.books?.tax, cell: (p) => amount(p.books?.tax), total: (rows) => sum(rows, (p) => p.books?.tax ?? 0) },
    { key: 'portal', header: 'GSTR-2B GST ₹', align: 'right', value: (p) => p.portal?.tax, cell: (p) => amount(p.portal?.tax), total: (rows) => sum(rows, (p) => p.portal?.tax ?? 0) },
    { key: 'gap', header: 'Difference ₹', align: 'right', priority: 2, value: difference, cell: (p) => amount(difference(p)), total: (rows) => sum(rows, difference) },
    { key: 'timing', header: 'Of it, in another month ₹', align: 'right', priority: 3, value: (p) => known(p, p.timing), cell: (p) => amount(known(p, p.timing)), total: (rows) => sum(rows, (p) => known(p, p.timing)) },
    {
      key: 'open', header: 'Open', align: 'right', value: (p) => known(p, p.open), total: (rows) => rows.reduce((n, p) => n + (known(p, p.open) ?? 0), 0),
      cell: (p) => <span className={cn('num', known(p, p.open) ? 'font-semibold text-warning' : 'text-faint')}>{known(p, p.open) || '–'}</span>,
    },
    {
      key: 'actions', header: 'Actions', align: 'right',
      cell: (p) => (
        <span className="flex justify-end gap-1">
          {canPrepare && p.ready && !p.signed_off && (
            <Button size="sm" variant={p.fetched ? 'ghost' : 'secondary'} disabled={busy} aria-label={`${p.fetched ? 'Fetch again' : failed[p.month] ? 'Retry' : 'Fetch'} ${periodLabel(p.covers)}`} onClick={() => start([p.month])}>
              {p.fetched ? 'Fetch again' : failed[p.month] ? 'Retry' : 'Fetch'}
            </Button>
          )}
          {p.run && (
            <Button size="sm" variant="secondary" aria-label={`Open ${periodLabel(p.covers)}`} onClick={() => go({ run: p.run })}>
              Open
            </Button>
          )}
        </span>
      ),
    },
  ]
  const lineColumns: GridColumn<PurchaseYearLine>[] = [
    { key: 'status', header: 'What', value: (x) => labels[x.status] ?? '', cell: (x) => <span className={cn('font-medium', x.open ? 'text-warning' : 'text-heading')}>{labels[x.status]}</span> },
    {
      key: 'supplier', header: 'Supplier', value: (x) => x.supplier, text: (x) => `${x.supplier} ${x.gstin}`,
      cell: (x) => (
        <span className="grid leading-tight">
          <span className="text-heading">{x.supplier}</span>
          <span className="num text-xs text-muted-foreground">{x.gstin}</span>
        </span>
      ),
    },
    {
      key: 'number', header: 'Document', value: (x) => x.number,
      cell: (x) => (
        <span className="grid leading-tight">
          <span className="num">{x.number}</span>
          <span className="text-xs text-muted-foreground">{[x.note && 'Credit note', formatDate(x.books_date ?? x.portal_date ?? '')].filter(Boolean).join(', ')}</span>
        </span>
      ),
    },
    { key: 'books_month', header: 'Booked in', priority: 3, value: (x) => x.books_month, text: (x) => (x.books_month ? periodName(x.books_month) : ''), cell: (x) => (x.books_month ? periodName(x.books_month) : '–') },
    { key: 'portal_month', header: 'GSTR-2B of', priority: 2, value: (x) => x.portal_month, text: (x) => (x.portal_month ? periodName(x.portal_month) : ''), cell: (x) => (x.portal_month ? periodName(x.portal_month) : '–') },
    { key: 'books_tax', header: 'Books GST ₹', align: 'right', value: (x) => x.books_tax, text: (x) => text(x.books_tax), cell: (x) => amount(x.books_tax) },
    { key: 'portal_tax', header: 'GSTR-2B GST ₹', align: 'right', value: (x) => x.portal_tax, text: (x) => text(x.portal_tax), cell: (x) => amount(x.portal_tax) },
    {
      key: 'edit', header: 'Correct', value: (x) => correct.label(x.edit),
      cell: (x) => correct.label(x.edit) ? (
        <Button size="sm" variant="secondary" aria-label={`${correct.label(x.edit)}: ${x.number}`} onClick={(e) => { e.stopPropagation(); startEdit(x) }}>
          {correct.label(x.edit)}
        </Button>
      ) : '–',
    },
    { key: 'remark', header: 'Remarks', priority: 3, value: (x) => x.remark, cell: (x) => <span className="block min-w-64 whitespace-normal text-xs text-muted-foreground">{x.remark}</span> },
  ]

  return (
    <section aria-label="Purchases for the full year" className="grid gap-5 [&>*]:min-w-0">
      <div className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3">
            {regs.length > 1 ? (
              <Select aria-label="GSTIN" className="w-auto" value={reg?.id} disabled={busy} onChange={(e) => go({ gstin: e.target.value })}>
                {regs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.gstin}
                  </option>
                ))}
              </Select>
            ) : (
              <span className="num font-semibold text-heading">{reg?.gstin}</span>
            )}
            <span className="text-sm text-muted-foreground">FY {fyLabel(fy)}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" disabled={!anyFetched || busy} onClick={() => void exportYear()}>
              <Download /> Excel for the auditor
            </Button>
            {canPrepare && (toFetch.length > 0 || busy) && (
              <Button loading={busy} onClick={() => start(toFetch)}>
                <CloudDownload /> {busy ? `${queue.length} to go` : anyFetched ? `Fetch the ${toFetch.length} left` : 'Fetch full year'}
              </Button>
            )}
          </div>
        </div>
        <p className="max-w-prose text-sm text-muted-foreground">
          The whole year’s purchases against every GSTR-2B that can carry them, up to October after the year ends. Signed-off months are read and never changed.
        </p>
        {stopped && (
          <p role="alert" className="text-sm text-destructive">
            {stopped}
          </p>
        )}
        {data && anyFetched && data.missing.length > 0 && !busy && (
          <p className="flex items-start gap-2 text-sm text-warning">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            {plural(data.missing.length, 'return period')} not fetched, so the year is not complete.
          </p>
        )}
        {data && data.unassigned > 0 && (
          <p className="text-sm text-warning">{plural(data.unassigned, 'purchase')} name none of this client’s GSTINs and are left out. Set the GSTIN on each bill to count it.</p>
        )}
      </div>

      {year.error && !data ? (
        <ErrorState error={year.error} retry={() => void year.refetch()} />
      ) : (
        <GridTable
          id="gst-purchase-year" section="gst" compact whole unsorted caption={`Purchases by return period, FY ${fyLabel(fy)}`} columns={periodColumns} rows={periods} loading={year.isLoading}
          rowKey={(p) => p.month} instead={<EmptyState title="No return period is over yet">This year’s first return period has not ended.</EmptyState>}
        />
      )}

      {data && anyFetched && (
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-[15px] font-semibold text-heading">{openCount === 0 ? 'No difference is open' : `${plural(openCount, 'difference')} still open`}</h2>
            <Select key={`${openCount}/${data.lines.length}`} aria-label="Show" className="w-auto" value={view} onChange={(e) => setView(e.target.value as View)}>
              <option value="open">Still open ({openCount})</option>
              {data.totals
                .filter((t) => t.status !== 'matched')
                .map((t) => (
                  <option key={t.status} value={t.status}>
                    {t.label} ({t.count})
                  </option>
                ))}
              <option value="all">Everything not plainly matched ({data.lines.length})</option>
            </Select>
          </div>
          <GridTable
            id="gst-purchase-year-lines" section="gst" caption="Documents" columns={lineColumns} rows={lines} rowKey={(x) => x.id} resetKey={`${reg?.id}/${fy}/${view}`}
            onOpen={(x) => x.run && go({ run: x.run })}
            instead={
              <EmptyState title={view === 'open' ? 'Nothing is open' : 'None of these'}>
                {view === 'open' ? `${plural(data.totals.find((t) => t.status === 'matched')?.count ?? 0, 'document')} matched in the same month.` : 'Choose another list above.'}
              </EmptyState>
            }
          />
        </div>
      )}

      {editing && <RowDialog clientId={clientId} way={editing} book={editing.book} portal={editing.portal} onClose={() => setEditing(null)} />}
      {waiting && reg && (
        <SignIn
          clientId={clientId} registrationId={reg.id} gstin={reg.gstin} username={reg.portal_username} onClose={() => setWaiting(null)}
          onConnected={() => {
            setWaiting(null)
            void run(waiting)
          }}
        />
      )}
    </section>
  )
}
