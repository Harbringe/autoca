// Payables and Receivables: what the client owes its suppliers, and what its customers owe it, bill by bill, aged.
//
// As at any date: only the settlements that had happened by then count, so last month's report stays what it was. Each party's
// bills are aged from the bill date into 0-30, 31-60, 61-90 and over 90 days. A debit or credit note shows as a negative
// against the bills it reverses, and money held on account or as an advance shows as a negative against the party, so the
// total beside each party is what is truly owed. Read from the same bills the party's ledger is checked against.

import { useQuery } from '@tanstack/react-query'
import { Fragment, useState } from 'react'
import { outstanding } from '@/api/queries/bills'
import { clientDetail } from '@/api/queries/clients'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Card } from '@/components/ui/card'
import { DateInput } from '@/components/ui/date-input'
import { Field } from '@/components/ui/field'
import { StackedBar, StackedBarSkeleton } from '@/components/charts/StackedBar'
import { StackedRows } from '@/components/charts/StackedRows'
import { PartyStatementDialog } from '@/features/bills/PartyStatementDialog'
import { AGE_BUCKETS, AGE_LABEL, ageSegments } from '@/lib/ageing'
import { formatCompact, formatDate, formatPaise, parseDate, plural } from '@/lib/format'

const SIDE = {
  payables: { title: 'Payables', who: 'suppliers' },
  receivables: { title: 'Receivables', who: 'customers' },
} as const

export function OutstandingReport({ clientId, side, fy }: { clientId: string; side: 'payables' | 'receivables'; fy?: number }) {
  const client = useQuery(clientDetail(clientId))
  // The year chosen at the top: its last day, or today while it is still running.
  const [asOfText, setAsOfText] = useState(() => {
    const today = new Date().toISOString().slice(0, 10)
    const yearEnd = fy === undefined ? today : `${fy + 1}-03-31`
    return formatDate(today < yearEnd ? today : yearEnd)
  })
  const asOf = parseDate(asOfText)
  const report = useQuery({ ...outstanding(clientId, side, asOf ?? ''), enabled: !!asOf })
  const [statement, setStatement] = useState<{ id: string; name: string } | null>(null)
  const words = SIDE[side]

  return (
    <Card className="p-5 print:border-0 print:p-0 print:shadow-none">
      <div className="mb-4 text-center">
        <h2 className="text-lg font-semibold text-heading">{client.data?.name}</h2>
        <div className="font-medium">{words.title}: what is owing, by {words.who}</div>
        <div className="text-sm text-muted-foreground">as at {asOf ? formatDate(asOf) : '…'}, aged from the bill date</div>
      </div>

      <div className="no-print mb-4 flex justify-center">
        <Field label="As at" error={asOfText && !asOf ? 'Enter a date as DD-MM-YYYY.' : undefined}>
          {(props) => <DateInput {...props} className="w-40" value={asOfText} onChange={(e) => setAsOfText(e.target.value)} />}
        </Field>
      </div>

      {report.isPending && asOf ? (
        <div aria-busy="true">
          <span className="sr-only">Preparing the report…</span>
          <StackedBarSkeleton className="mb-4" />
        </div>
      ) : report.isError ? (
        <ErrorState error={report.error} retry={() => void report.refetch()} />
      ) : !report.data || report.data.parties.length === 0 ? (
        <div className="grid gap-4">
          <StackedBar
            segments={ageSegments({})}
            ariaLabel={`${words.title}: nothing outstanding`}
            caption={`${words.title} by age of the bill: nothing outstanding`}
            empty="The ageing bar fills as bills are booked."
            className="no-print mx-auto w-full max-w-xl"
          />
        <EmptyState title={`Nothing is outstanding to ${words.who}`}>
          {asOf ? `On ${formatDate(asOf)} no bill is unpaid. ` : ''}Book a {side === 'payables' ? 'purchase' : 'sales'} voucher in Purchases & Sales to see it here.
        </EmptyState>
        </div>
      ) : (
        <>
        <div className="no-print mb-5 grid gap-5 rounded-lg border bg-surface-2 p-4">
          <StackedBar
            segments={ageSegments(report.data.bucket_paise)}
            ariaLabel={`${words.title} by age of the bill: ${formatCompact(Object.values(report.data.bucket_paise).reduce((n, v) => n + Math.max(v ?? 0, 0), 0))} in bills`}
            caption={`${words.title} by age of the bill, as at ${asOf ? formatDate(asOf) : ''}`}
          />
          <div>
            <h3 className="mb-2 text-sm font-semibold text-heading">Largest balances, by age</h3>
            <StackedRows
              ariaLabel={`The ${Math.min(report.data.parties.length, 8)} largest balances by age of the bill`}
              caption={`Largest ${words.who} balances by age of the bill`}
              rows={[...report.data.parties]
                .filter((p) => p.total_paise > 0)
                .sort((a, b) => b.total_paise - a.total_paise)
                .slice(0, 8)
                .map((p) => ({
                  key: p.party,
                  label: p.name,
                  totalLabel: formatCompact(p.total_paise),
                  parts: ageSegments(p.bucket_paise).map((seg, i) => ({ name: AGE_LABEL[AGE_BUCKETS[i]!], value: seg.value, tone: seg.tone, full: formatPaise(seg.value) })),
                }))}
            />
          </div>
        </div>
        <div className="relative overflow-x-auto">
          <table className="report-grid w-full min-w-[40rem] text-sm">
            <caption className="sr-only">{words.title} as at {asOf ? formatDate(asOf) : ''}</caption>
            <thead className="border-b text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="py-1.5 text-left font-medium">Party / invoice</th>
                <th scope="col" className="py-1.5 text-left font-medium">Date</th>
                <th scope="col" className="py-1.5 text-right font-medium">Days</th>
                {report.data.buckets.map((b) => (
                  <th key={b} scope="col" className="py-1.5 text-right font-medium">{b} (₹)</th>
                ))}
                <th scope="col" className="py-1.5 text-right font-medium">Total (₹)</th>
              </tr>
            </thead>
            {report.data.parties.map((party) => (
              <tbody key={party.party} className="border-b">
                <tr className="bg-muted/40 font-medium">
                  <th scope="row" className="py-1.5 text-left" colSpan={3}>
                    <button
                      type="button"
                      className="underline decoration-dotted underline-offset-2 hover:decoration-solid print:no-underline"
                      onClick={() => setStatement({ id: party.party, name: party.name })}
                      title="Open this party’s statement of account"
                    >
                      {party.name}
                    </button>
                    {party.gstin_last4 && <span className="ml-2 text-xs font-normal text-muted-foreground">GSTIN …{party.gstin_last4}</span>}
                  </th>
                  {report.data.buckets.map((b) => (
                    <td key={b} className="py-1.5 text-right tabular-nums">{party.bucket_paise[b] ? formatPaise(party.bucket_paise[b]!, { symbol: false }) : '—'}</td>
                  ))}
                  <td className="py-1.5 text-right tabular-nums">{formatPaise(party.total_paise, { symbol: false })}</td>
                </tr>
                {party.bills.map((b) => (
                  <Fragment key={b.bill}>
                    <tr className="text-muted-foreground">
                      <td className="py-1 pl-4">{b.kind_display} {b.reference}</td>
                      <td className="py-1">{formatDate(b.bill_date)}</td>
                      <td className="py-1 text-right tabular-nums">{b.age_days}</td>
                      {report.data.buckets.map((bucket) => (
                        <td key={bucket} className="py-1 text-right tabular-nums">{bucket === b.bucket ? b.open_display.replace('₹', '') : ''}</td>
                      ))}
                      <td className="py-1 text-right tabular-nums">{b.open_display.replace('₹', '')}</td>
                    </tr>
                  </Fragment>
                ))}
                {party.on_account_paise !== 0 && (
                  <tr className="text-muted-foreground">
                    <td className="py-1 pl-4" colSpan={3}>
                      {party.on_account_paise < 0 ? 'Paid on account or in advance' : 'Owed without a bill (the ledger shows more than its bills)'}
                    </td>
                    {report.data.buckets.map((b) => <td key={b} />)}
                    <td className="py-1 text-right tabular-nums">{party.on_account_display.replace('₹', '')}</td>
                  </tr>
                )}
              </tbody>
            ))}
            <tfoot className="font-semibold">
              <tr className="border-t-2">
                <td className="py-2" colSpan={3}>Total ({plural(report.data.parties.length, 'party', 'parties')})</td>
                {report.data.buckets.map((b) => (
                  <td key={b} className="py-2 text-right tabular-nums">{report.data.bucket_paise[b] ? formatPaise(report.data.bucket_paise[b]!, { symbol: false }) : '—'}</td>
                ))}
                <td className="py-2 text-right tabular-nums">{formatPaise(report.data.total_paise, { symbol: false })}</td>
              </tr>
              {report.data.on_account_paise !== 0 && (
                <tr className="font-normal text-muted-foreground">
                  <td className="py-1" colSpan={3 + report.data.buckets.length}>
                    {report.data.on_account_paise < 0
                      ? `Includes ${formatPaise(-report.data.on_account_paise)} paid on account or in advance, which lowers the total.`
                      : `Includes ${formatPaise(report.data.on_account_paise)} owed without a bill.`}
                  </td>
                  <td />
                </tr>
              )}
              {report.data.applied_paise > 0 && (
                <tr className="font-normal text-muted-foreground">
                  <td className="py-1" colSpan={4 + report.data.buckets.length}>
                    {formatPaise(report.data.applied_paise)} of {side === 'payables' ? 'payments' : 'receipts'} named no bill; they are set against
                    each party’s oldest bills first, so every total agrees with the party’s ledger.
                  </td>
                </tr>
              )}
            </tfoot>
          </table>
        </div>
        </>
      )}

      {statement && (
        <PartyStatementDialog clientId={clientId} partyId={statement.id} partyName={statement.name} onClose={() => setStatement(null)} />
      )}
    </Card>
  )
}
