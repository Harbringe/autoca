// A return's own rows, table by table, with boxes where a person may type. What is typed is kept by the caller until it is saved.

import type { SheetRow } from '@/api/queries/gstReturns'
import { Input } from '@/components/ui/input'
import { formatPaise } from '@/lib/format'
import { groups } from './figures'

const COLUMNS: [string, string][] = [
  ['txval', 'Value'], ['inter', 'From other states'], ['intra', 'Within the state'], ['iamt', 'IGST'], ['camt', 'CGST'], ['samt', 'SGST'], ['csamt', 'Cess'], ['txpyble', 'Payable'], ['txpaid', 'Paid'],
  ['intr', 'Interest'], ['fee', 'Late fee'], ['pen', 'Penalty'], ['value', 'Value'], ['itc', 'Credit'], ['eligible', 'Eligible credit'], ['amount', 'Amount'],
]
const rupees = (paise: number) => (paise === 0 ? '–' : formatPaise(paise, { symbol: false }))

export function ReturnSheet({ title, rows: all, canType, edits, setEdits }: {
  title: string
  rows: SheetRow[]
  canType: boolean
  /** By `row key|column`, as typed. */
  edits: Record<string, string>
  setEdits: (next: Record<string, string>) => void
}) {
  const cell = (row: SheetRow, column: string, label: string) => {
    const at = `${row.key}|${column}`
    if (!(column in row.values) && !row.editable.includes(column)) return null
    const held = row.values[column] ?? 0
    if (!canType || !row.editable.includes(column)) return rupees(held)
    return (
      <Input
        aria-label={`${row.label}: ${label}`} inputMode="decimal" className="ml-auto h-8 w-28 text-right"
        value={edits[at] ?? (held ? String(held / 100) : '')} onChange={(e) => setEdits({ ...edits, [at]: e.target.value })}
      />
    )
  }
  return groups(all).map(([name, rows]) => {
    const columns = COLUMNS.filter(([c]) => rows.some((r) => c in r.values || r.editable.includes(c)))
    const heading = /^\d/.test(name) ? `Table ${name}` : name
    return (
      <table key={name} className="report-grid w-full" aria-label={`${title} ${heading.replace('Table', 'table')}`}>
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="py-1 font-medium">{heading}</th>
            {columns.map(([c, label]) => (
              <th key={c} className="py-1 text-right font-medium">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} className="border-t border-border-strong">
              <td className="py-1">{row.table === name ? '' : `${row.table} `}{row.label}</td>
              {columns.map(([c, label]) => (
                <td key={c} className="py-1 text-right tabular-nums">{cell(row, c, label)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    )
  })
}
