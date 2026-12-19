// The stock movements no invoice carries (opening stock, a count found different, a move between godowns), listed under the Day Book
// the way Tally lists its stock journals: they are in the stock register and carry no accounting entry of their own.

import { useQuery } from '@tanstack/react-query'
import { raw } from '@/api/client'
import { V1 } from '@/api/queries/clients'
import { GridTable } from '@/components/ca/GridTable'
import { formatDate } from '@/lib/format'

interface Row {
  id: string
  kind: string
  kind_display: string
  entry_date: string
  direction: 'IN' | 'OUT'
  name: string
  unit: string
  quantity: string
  note: string
}

const plain = (q: string) => (q.includes('.') ? q.replace(/0+$/, '').replace(/\.$/, '') : q)

export function StockVouchers({ clientId, fy }: { clientId: string; fy: number }) {
  const rows = useQuery({
    queryKey: ['stock-entries', clientId],
    queryFn: () => raw.get<{ results: Row[] }>(`${V1}/clients/${clientId}/stock-entries/`),
  })
  const from = `${fy}-04-01`
  const to = `${fy + 1}-03-31`
  const mine = (rows.data?.results ?? []).filter((r) => r.kind !== 'TALLY' && r.entry_date >= from && r.entry_date <= to)
  if (mine.length === 0) return null

  return (
    <section aria-label="Stock vouchers" className="rounded-md border border-line p-3 text-sm">
      <h3 className="font-medium">Stock vouchers</h3>
      <p className="mt-1 text-xs text-muted-foreground">
        Opening stock, counts and moves between godowns. They are in the stock register and carry no accounting entry; the year&apos;s closing stock
        reaches the books through the closing-stock figure.
      </p>
      <div className="mt-2">
        <GridTable
          id="stock-vouchers"
          section="daybook"
          caption="Stock vouchers of the year"
          exportName={`Stock vouchers FY ${fy}-${String(fy + 1).slice(2)}`}
          rows={mine}
          rowKey={(r) => r.id}
          columns={[
            { key: 'date', header: 'Date', value: (r) => r.entry_date, text: (r) => formatDate(r.entry_date) },
            { key: 'type', header: 'Type', value: (r) => r.kind_display },
            { key: 'item', header: 'Item', optional: false, value: (r) => r.name },
            { key: 'qty', header: 'Quantity', align: 'right', value: (r) => Number(r.quantity) * (r.direction === 'IN' ? 1 : -1), text: (r) => `${r.direction === 'IN' ? '+' : '−'}${plain(r.quantity)} ${r.unit}` },
            { key: 'note', header: 'Note', priority: 2, value: (r) => r.note },
          ]}
        />
      </div>
    </section>
  )
}
