// A GSTIN's sales for a year: each return period's books, GSTR-1 and GSTR-3B side by side, and fetching the returns from the portal.

import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { CloudDownload, Download } from 'lucide-react'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { gstRegistrations } from '@/api/queries/gst'
import { salesYear, salesYearExport, useSalesActions, type SalesPeriod } from '@/api/queries/gstSales'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { Money } from '@/components/ca/Money'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { useFy } from '@/features/shell/useFy'
import { fyLabel, plural } from '@/lib/format'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { saveFile } from '@/platform/download'
import { useSession } from '@/session/session'
import { SignIn } from './PortalFetch'
import { periodLabel, standing } from './sales'

type Sum = { taxable: number; tax: number } | null

const gap = (a: Sum, b: Sum): number | null => (a && b ? a.tax - b.tax : null)

function Figure({ sum }: { sum: Sum }) {
  if (!sum) return <span className="text-faint">–</span>
  return (
    <span className="grid justify-items-end leading-tight">
      <Money paise={sum.tax} symbol={false} />
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        on <Money paise={sum.taxable} symbol={false} />
      </span>
    </span>
  )
}

function Gap({ paise }: { paise: number | null }) {
  if (paise === null) return <span className="text-faint">–</span>
  return (
    <span className={cn(Math.abs(paise) > 100 && 'font-semibold text-warning')}>
      <Money paise={paise} symbol={false} dash />
    </span>
  )
}

export function SalesYear({ clientId, registration: asked }: { clientId: string; registration?: string }) {
  const { can } = useSession()
  const { fy } = useFy()
  const navigate = useNavigate()
  const registrations = useQuery(gstRegistrations(clientId))
  const regs = registrations.data ?? []
  const reg = regs.find((r) => r.id === asked) ?? regs[0]
  const year = useQuery(salesYear(clientId, reg?.id ?? '', fy))
  const { fetch } = useSalesActions(clientId, reg?.id ?? '')
  /** Periods still to be fetched, the first being the one under way. */
  const [queue, setQueue] = useState<string[]>([])
  const [waiting, setWaiting] = useState<string[] | null>(null)
  const [error, setError] = useState('')

  const go = (search: Record<string, unknown>) =>
    void navigate({ to: '/clients/$clientId/gst' as never, params: { clientId } as never, search: ((prev: Record<string, unknown>) => ({ ...prev, ...search })) as never })

  async function run(months: string[]) {
    setError('')
    let done = 0
    try {
      for (const [i, month] of months.entries()) {
        setQueue(months.slice(i))
        await fetch.mutateAsync(month)
        done += 1
      }
      toast.success(`${plural(done, 'period')} fetched from the GST portal`)
    } catch (e) {
      setError(`${done > 0 ? `${plural(done, 'period')} fetched, then: ` : ''}${messageOf(e)}`)
    } finally {
      setQueue([])
    }
  }
  // Signed in: fetch now. Otherwise ask for the OTP first, and fetch once connected.
  const start = (months: string[]) => (reg?.portal_connected ? void run(months) : setWaiting(months))

  async function exportYear() {
    try {
      const { blob, filename } = await salesYearExport(clientId, reg!.id, fy)
      await saveFile(filename ?? `gstr1-reconciliation-FY${fy}.xlsx`, blob)
    } catch (e) {
      toast.error(`Could not export. ${messageOf(e)}`)
    }
  }

  if (registrations.error && !registrations.data) return <ErrorState error={registrations.error} retry={() => void registrations.refetch()} />
  if (registrations.data && !reg) return <EmptyState title="No GSTIN yet">Add the client’s GSTIN under Purchases (GSTR-2B), then come back.</EmptyState>

  const periods = year.data?.periods
  const canPrepare = can('gst.prepare')
  const busy = queue.length > 0
  const missing = (periods ?? []).filter((p) => !p.fetched).map((p) => p.month)
  const columns: GridColumn<SalesPeriod>[] = [
    {
      key: 'period', header: 'Return period', optional: false, value: (p) => p.month, text: (p) => periodLabel(p.covers),
      cell: (p) => (
        <span className="grid leading-tight">
          <span className="font-medium text-heading">{periodLabel(p.covers)}</span>
          {p.source === 'file' && <span className="text-xs text-muted-foreground">from the Tally file</span>}
        </span>
      ),
    },
    {
      key: 'status', header: 'Status', value: (p) => standing(p).words,
      cell: (p) => (queue[0] === p.month ? <span role="status">Fetching…</span> : <Badge tone={standing(p).tone}>{standing(p).words}</Badge>),
    },
    { key: 'books', header: 'Books GST ₹', align: 'right', value: (p) => p.ours.tax, cell: (p) => <Figure sum={p.ours} /> },
    { key: 'gstr1', header: 'GSTR-1 GST ₹', align: 'right', value: (p) => p.gstr1?.tax, cell: (p) => <Figure sum={p.gstr1} /> },
    { key: 'gap1', header: 'GSTR-1 less books ₹', align: 'right', priority: 2, value: (p) => gap(p.gstr1, p.ours), cell: (p) => <Gap paise={gap(p.gstr1, p.ours)} /> },
    { key: 'gstr3b', header: 'GSTR-3B GST ₹', align: 'right', priority: 2, value: (p) => p.gstr3b?.tax, cell: (p) => (p.gstr3b_unread ? <span className="text-warning">Not read</span> : p.fetched && !p.gstr3b_filed ? <span className="text-muted-foreground">Not filed</span> : <Figure sum={p.gstr3b} />) },
    { key: 'gap3', header: 'GSTR-1 less GSTR-3B ₹', align: 'right', priority: 3, value: (p) => gap(p.gstr1_for_3b, p.gstr3b), cell: (p) => <Gap paise={gap(p.gstr1_for_3b, p.gstr3b)} /> },
    {
      key: 'open', header: 'Actions', align: 'right',
      cell: (p) => (
        <span className="flex justify-end" onClick={(e) => e.stopPropagation()}>
          {p.fetched ? (
            <Button size="sm" variant="secondary" aria-label={`Open ${periodLabel(p.covers)}`} onClick={() => go({ gstin: reg!.id, sales: p.month })}>
              Open
            </Button>
          ) : canPrepare ? (
            <Button size="sm" variant="secondary" disabled={busy} aria-label={`Fetch ${periodLabel(p.covers)}`} onClick={() => start([p.month])}>
              Fetch
            </Button>
          ) : null}
        </span>
      ),
    },
  ]

  return (
    <section aria-label="Sales reconciliation" className="grid gap-3 [&>*]:min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          {regs.length > 1 ? (
            <Select aria-label="GSTIN" className="w-auto" value={reg?.id} disabled={busy} onChange={(e) => go({ gstin: e.target.value, sales: 'year' })}>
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
          <Button variant="secondary" disabled={!periods?.some((p) => p.fetched)} onClick={() => void exportYear()}>
            <Download /> Export to Excel
          </Button>
          {canPrepare && (missing.length > 0 || busy) && (
            <Button loading={busy} onClick={() => start(missing)}>
              <CloudDownload /> {busy ? `${queue.length} to go` : `Fetch ${plural(missing.length, 'period')} from the portal`}
            </Button>
          )}
        </div>
      </div>
      <p className="text-sm text-muted-foreground">
        The books against the GSTR-1 on the GST portal, and that against the GSTR-3B, whoever filed them. Fetching only reads; nothing on the portal changes.
      </p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {year.error && !periods ? (
        <ErrorState error={year.error} retry={() => void year.refetch()} />
      ) : (
        <GridTable
          id="gst-sales-year" section="gst" compact whole unsorted caption={`Sales by return period, FY ${fyLabel(fy)}`} columns={columns} rows={periods} loading={year.isLoading}
          rowKey={(p) => p.month} onOpen={(p) => p.fetched && go({ gstin: reg!.id, sales: p.month })}
          instead={<EmptyState title="No period is over yet">This year’s first return period has not ended.</EmptyState>}
        />
      )}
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
