// A quarterly filer's tax for the first or second month of a quarter (PMT-06): the two ways of working it out, the challan to make on the GST
// portal, and whether the money has reached the cash ledger. A month that has a GSTR-3B of its own shows that instead (`otherwise`).

import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { messageOf } from '@/api/errors'
import { monthlyTax, useMonthlyTaxActions, type HeadAmounts, type MonthlyMethod, type MonthlyWay } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { formatDate, formatDateTime, formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { PortalConnection } from '@/features/gst/PortalConnection'
import { useSession } from '@/session/session'
import { Challan } from './Challan'

const HEADS = [['igst', 'IGST'], ['cgst', 'CGST'], ['sgst', 'SGST'], ['cess', 'Cess']] as const
const total = (a: HeadAmounts) => HEADS.reduce((sum, [h]) => sum + a[h], 0)
const words = (a: HeadAmounts) => HEADS.filter(([h]) => a[h]).map(([h, name]) => `${name} ${formatPaise(a[h])}`).join(', ') || 'nothing'
const WAYS: [MonthlyMethod, string][] = [['fixed', 'Fixed sum'], ['self_assessed', 'Worked out from the books']]

export function MonthlyTax({ clientId, registration, month, otherwise }: { clientId: string; registration: string; month: string; otherwise: ReactNode }) {
  const { can } = useSession()
  const query = useQuery(monthlyTax(clientId, registration, month))
  const { fetch, choose } = useMonthlyTaxActions(clientId, registration, month)
  const s = query.data
  if (query.isPending) return null
  if (!s?.applies) return otherwise
  const prepare = can('gst.prepare')
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const chosen: MonthlyWay | null = s.method ? s[s.method] : null

  return (
    <section aria-label="This month's tax" className="grid gap-3 rounded-md border border-line p-3">
      <h4 className="font-medium">This month’s tax, due {formatDate(s.due_on)}</h4>
      <p className="text-muted-foreground">
        A quarterly filer deposits tax for the first two months of a quarter by a PMT-06 challan, made on the GST portal with the reason “Monthly payment for quarterly taxpayer”. Either way can be used, month by month.
      </p>
      {s.nothing_needed && <p role="status">The cash ledger already covers the tax on this quarter so far, so nothing need be deposited.</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        {WAYS.map(([key, name]) => {
          const way = s[key]
          return (
            <div key={key} className="grid content-start gap-1 rounded-md border border-border-strong p-3" aria-label={name} role="group">
              <p className="font-medium">{name}</p>
              {way?.amounts && <p className="text-lg tabular-nums">{formatPaise(total(way.amounts))}</p>}
              {way?.amounts && <p>{words(way.amounts)}</p>}
              <p className="text-muted-foreground">{way?.why}</p>
              {key === 'fixed' && way?.available && <p className="text-muted-foreground">No interest if this is deposited in time and the quarter’s GSTR-3B is filed in time.</p>}
              {prepare && way?.available && (
                <div>
                  <Button size="sm" variant="outline" disabled={choose.isPending || s.method === key} onClick={() => choose.mutate(key, { onError: fail })}>{s.method === key ? 'Chosen' : 'Use this'}</Button>
                </div>
              )}
            </div>
          )
        })}
      </div>
      {chosen?.still && s.fetched_at && !(total(chosen.still) === 0) && !s.nothing_needed && (
        <Challan short={HEADS.map(([h]) => ({ head: h, kind: 'tax', short_paise: chosen.still![h] })).filter((x) => x.short_paise)} why="Still to deposit on the GST portal:" />
      )}
      {chosen?.still && s.fetched_at && total(chosen.still) === 0 && !s.nothing_needed && <p role="status">This month’s deposit has reached the cash ledger.</p>}
      {s.deposits.length > 0 && (
        <ul aria-label="Deposits found">
          {s.deposits.map((d) => (
            <li key={`${d.reference}${d.date}`}>Deposited {d.date}: {words(d)} ({d.reference})</li>
          ))}
        </ul>
      )}
      {s.remarks.map((r) => (
        <p key={r}>{r}</p>
      ))}
      {prepare && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" loading={fetch.isPending} onClick={() => fetch.mutate(undefined, { onSuccess: () => void toast.success('Read from the portal'), onError: fail })}>Read the ledgers from the portal</Button>
          <span className="text-muted-foreground">{s.fetched_at ? `Read ${formatDateTime(s.fetched_at)}. The cash ledger held ${s.cash_balance ? words(s.cash_balance) : 'nothing'}.` : 'Needed for the fixed sum, and to see whether a deposit has arrived.'}</span>
        </div>
      )}
      <dl>
        <PortalConnection clientId={clientId} />
      </dl>
    </section>
  )
}
