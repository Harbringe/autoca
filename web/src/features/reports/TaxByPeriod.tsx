// From February 2026 a GSTR-3B says which months its tax belongs to, since interest on late tax is worked out from it. Asked after the tax is
// paid and before filing.

import { useState } from 'react'
import type { Breakup, PeriodTax } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { formatPaise, parseRupees } from '@/lib/format'
import { toast } from '@/lib/toast'

const HEADS = [['igst', 'IGST'], ['cgst', 'CGST'], ['sgst', 'SGST'], ['cess', 'Cess']] as const
type Typed = Record<keyof PeriodTax, string>
const typed = (row: PeriodTax): Typed => ({ month: row.month, igst: String(row.igst / 100), cgst: String(row.cgst / 100), sgst: String(row.sgst / 100), cess: String(row.cess / 100) })

export function TaxByPeriod({ breakup, canConfirm, busy, onConfirm }: { breakup: Breakup; canConfirm: boolean; busy: boolean; onConfirm: (rows: PeriodTax[]) => void }) {
  const [rows, setRows] = useState(() => breakup.rows.map(typed))
  const open = canConfirm && !breakup.confirmed_at
  const set = (at: number, key: keyof Typed, value: string) => setRows(rows.map((r, i) => (i === at ? { ...r, [key]: value } : r)))

  function confirm() {
    const out: PeriodTax[] = []
    for (const row of rows) {
      const [igst, cgst, sgst, cess] = HEADS.map(([h]) => (row[h].trim() ? parseRupees(row[h]) : 0))
      if (!/^20\d\d-(0[1-9]|1[0-2])$/.test(row.month) || igst == null || cgst == null || sgst == null || cess == null) {
        return void toast.error('Give a month like 2026-01 and amounts in rupees in every row.')
      }
      out.push({ month: row.month, igst, cgst, sgst, cess })
    }
    onConfirm(out)
  }

  return (
    <div className="grid gap-2 border-t border-border-strong pt-3" aria-label="Which months the tax belongs to" role="group">
      <p className="font-medium">Which months the tax belongs to</p>
      <p className="text-muted-foreground">
        {breakup.confirmed_at
          ? 'Kept on the portal.'
          : `${breakup.from_portal ? 'The portal filled this from the dates in the GSTR-1.' : 'All of it is shown as this period’s.'} If some is on sales of an earlier month, give that month its share: the totals must stay the same.`}
      </p>
      {rows.map((row, at) => (
        <div key={at} className="flex flex-wrap items-center gap-2">
          {open ? (
            <>
              <Input aria-label={`Month, row ${at + 1}`} placeholder="2026-01" className="w-28" value={row.month} onChange={(e) => set(at, 'month', e.target.value)} />
              {HEADS.map(([h, name]) => (
                <Input key={h} aria-label={`${name}, row ${at + 1}`} placeholder={name} inputMode="decimal" className="w-28 text-right" value={row[h]} onChange={(e) => set(at, h, e.target.value)} />
              ))}
              {rows.length > 1 && <Button size="sm" variant="ghost" onClick={() => setRows(rows.filter((_, i) => i !== at))}>Take out</Button>}
            </>
          ) : (
            <span>
              {row.month}: {HEADS.filter(([h]) => Number(row[h])).map(([h, name]) => `${name} ${formatPaise(Math.round(Number(row[h]) * 100))}`).join(', ') || 'nothing'}
            </span>
          )}
        </div>
      ))}
      {open && (
        <div className="flex gap-2">
          <Button size="sm" disabled={busy} onClick={confirm}>Confirm the months</Button>
          <Button size="sm" variant="ghost" onClick={() => setRows([...rows, { month: '', igst: '', cgst: '', sgst: '', cess: '' }])}>Add a month</Button>
        </div>
      )}
    </div>
  )
}
