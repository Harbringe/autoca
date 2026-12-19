// TDS on the bills against TDS in the books, quarter by quarter: what was deducted, what was deposited, and whether each deposit has a
// challan behind it. Reads only.

import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import { tdsTieOut } from '@/api/queries/bills'
import { GridTable } from '@/components/ca/GridTable'
import { useFy } from '@/features/shell/useFy'
import { formatPaise } from '@/lib/format'

const money = (paise: number) => (paise === 0 ? '–' : formatPaise(paise, { symbol: false }))
const QUARTER = ['', 'Apr–Jun', 'Jul–Sep', 'Oct–Dec', 'Jan–Mar']

export function TdsTieOutCard({ clientId }: { clientId: string }) {
  const { fy } = useFy()
  const query = useQuery(tdsTieOut(clientId, fy))
  const d = query.data
  if (!d || !d.has_ledger) return null

  return (
    <section aria-label="TDS against the books" className="grid gap-2 rounded-md border border-line p-3 text-sm">
      <h2 className="text-[15px] font-semibold text-heading">TDS against the books</h2>
      <p className="flex items-center gap-2">
        {d.agrees ? <CheckCircle2 className="size-4 shrink-0" aria-hidden /> : <AlertTriangle className="size-4 shrink-0" aria-hidden />}
        {d.agrees
          ? `The bills, the TDS Payable ledger and the challans agree. Still to deposit: ${formatPaise(d.still_to_deposit_paise)}.`
          : 'Something does not agree: see the quarters below.'}
      </p>
      {d.without_section_paise > 0 && (
        <p role="status">{formatPaise(d.without_section_paise)} was deducted on bills with no section, so it cannot be reported in the return.</p>
      )}
      <GridTable
        id="tds-quarters"
        section="registers"
        compact whole
        caption="TDS by quarter"
        rows={d.quarters}
        rowKey={(q) => String(q.quarter)}
        columns={[
          { key: 'quarter', header: 'Quarter', value: (q) => q.quarter, text: (q) => QUARTER[q.quarter] ?? '' },
          { key: 'bills', header: 'Bills say', align: 'right', value: (q) => q.bills_paise, text: (q) => money(q.bills_paise) },
          { key: 'credited', header: 'Ledger credited (bills)', align: 'right', value: (q) => q.credited_from_bills_paise, text: (q) => money(q.credited_from_bills_paise) },
          { key: 'other', header: 'Salary and other', align: 'right', value: (q) => q.credited_other_paise, text: (q) => money(q.credited_other_paise) },
          { key: 'deposited', header: 'Deposited', align: 'right', value: (q) => q.deposited_paise, text: (q) => money(q.deposited_paise) },
          { key: 'challan', header: 'With challan', align: 'right', value: (q) => q.with_challan_paise, text: (q) => money(q.with_challan_paise) },
          { key: 'difference', header: 'Difference', align: 'right', value: (q) => q.bills_difference_paise || -q.without_challan_paise, text: (q) => money(q.bills_difference_paise || -q.without_challan_paise) },
        ]}
      />
    </section>
  )
}
