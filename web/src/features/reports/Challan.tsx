// What a challan on the GST portal must hold: one amount for each tax and each kind (tax, interest, late fee), as the portal's own form asks.

import type { Payment } from '@/api/queries/gstReturns'
import { formatPaise } from '@/lib/format'

const HEADS = ['cgst', 'sgst', 'igst', 'cess'] as const
const KINDS = ['tax', 'interest', 'late fee'] as const

export function Challan({ short, why = 'The cash ledger does not hold enough. Make a challan on the GST portal for this much, pay it, then compare again:' }: { short?: Payment['short']; why?: string }) {
  if (!short?.length) return null
  const of = (head: string, kind?: string) => short.filter((x) => x.head === head && (!kind || x.kind === kind)).reduce((sum, x) => sum + x.short_paise, 0)
  const kinds = KINDS.filter((kind) => short.some((x) => x.kind === kind))
  const heads = HEADS.filter((head) => of(head) > 0)
  return (
    <div role="alert" className="grid max-w-xl gap-2">
      <p className="text-destructive">{why}</p>
      <table className="report-grid w-full" aria-label="Challan to make">
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="py-1 font-medium">Challan</th>
            {kinds.map((kind) => (
              <th key={kind} className="py-1 text-right font-medium">{kind[0]!.toUpperCase() + kind.slice(1)}</th>
            ))}
            <th className="py-1 text-right font-medium">Total</th>
          </tr>
        </thead>
        <tbody>
          {heads.map((head) => (
            <tr key={head} className="border-t border-border-strong">
              <td className="py-1">{head === 'cess' ? 'Cess' : head.toUpperCase()}</td>
              {kinds.map((kind) => (
                <td key={kind} className="py-1 text-right tabular-nums">{of(head, kind) ? formatPaise(of(head, kind)) : '–'}</td>
              ))}
              <td className="py-1 text-right tabular-nums">{formatPaise(of(head))}</td>
            </tr>
          ))}
          <tr className="border-t border-border-strong font-medium">
            <td className="py-1" colSpan={kinds.length + 1}>Challan total</td>
            <td className="py-1 text-right tabular-nums">{formatPaise(short.reduce((sum, x) => sum + x.short_paise, 0))}</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}
