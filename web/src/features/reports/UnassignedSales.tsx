// Sales booked without one of the client's GSTINs, when it has several. They are in no return until a person says whose they are.

import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { useSetBillsGstin, type Gstr1 } from '@/api/queries/books'
import { Button } from '@/components/ui/button'
import { formatDate, formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

export function UnassignedSales({ clientId, data }: { clientId: string; data: Gstr1 }) {
  const { can } = useSession()
  const save = useSetBillsGstin(clientId)
  const bills = data.unassigned_bills
  const [left, setLeft] = useState<string[]>([]) // the ones unticked
  const [to, setTo] = useState('')
  const chosen = bills.filter((b) => !left.includes(b.bill)).map((b) => b.bill)

  return (
    <div className="grid gap-2 rounded-md border border-line p-3">
      <h4 className="font-medium">Sales with no GSTIN of the client's</h4>
      <p className="text-muted-foreground">{bills.length} sale(s) are in none of the client's returns. Choose the GSTIN they were made under.</p>
      <ul className="grid max-h-64 gap-1 overflow-y-auto">
        {bills.map((b) => (
          <li key={b.bill}>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={!left.includes(b.bill)}
                onChange={(e) => setLeft((was) => (e.target.checked ? was.filter((x) => x !== b.bill) : [...was, b.bill]))}
              />
              <span className="min-w-48">
                {b.number} · {formatDate(b.date)} · {b.party}
              </span>
              <span className="tabular-nums">{formatPaise(b.value_paise, { symbol: false })}</span>
            </label>
          </li>
        ))}
      </ul>
      {can('ledger.manage') && (
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="GSTIN for these sales" className="h-9 rounded-md border border-border-strong bg-transparent px-2" value={to} onChange={(e) => setTo(e.target.value)}>
            <option value="">Choose a GSTIN</option>
            {data.registrations.map((r) => (
              <option key={r.id} value={r.id}>
                {r.gstin}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            disabled={!to || chosen.length === 0 || chosen.length > 500 || save.isPending}
            onClick={() =>
              save.mutate({ bills: chosen, registration: to }, { onSuccess: () => toast.success(`${chosen.length} sale(s) put under the GSTIN`), onError: (e) => toast.error(messageOf(e)) })
            }
          >
            Put {chosen.length} under this GSTIN
          </Button>
        </div>
      )}
    </div>
  )
}
