// What did not pass when the file was read, each with a link that goes to the box on the form where it is put right.

import type { InvoiceReading } from '@/api/types'
import { cn } from '@/lib/utils'
import { failedChecks } from './prefill'

/** The part of the form each check is about. The form marks its parts with `data-bill-part`. */
const PART: Record<string, string> = {
  invoice_no: 'number', invoice_date: 'date', gstin: 'party', name_spelling: 'party', seller_from_head: 'party', other_client: 'party',
  size_price: 'items', product_choice: 'items', items: 'items',
  amounts_found: 'totals', arithmetic: 'totals', tax_split: 'totals', repaired_figure: 'totals', gst_amount: 'totals',
  // What the reader says it was not sure of, by field.
  buyer_name: 'party', supplier_name: 'party', buyer_gstin: 'party', supplier_gstin: 'party',
}

export function showPart(form: HTMLElement | null, check: string) {
  const part = form?.querySelector<HTMLElement>(`[data-bill-part="${PART[check] ?? 'totals'}"]`)
  part?.scrollIntoView?.({ block: 'center' })
  part?.querySelector<HTMLElement>('input, select, button')?.focus({ preventScroll: true })
}

export function FailedChecks({ reading, formId }: { reading: InvoiceReading; formId: string }) {
  const failed = failedChecks(reading)
  if (!failed.length) return null
  const onlyRepaired = failed.every((c) => c.name === 'repaired_figure')
  return (
    <ul aria-label="Check these against the page" className={cn('mb-3 grid gap-1 rounded-md border p-2 text-sm', onlyRepaired ? 'border-warning/40 bg-warning-bg' : 'border-destructive/40 bg-destructive-bg')}>
      {failed.map((c, i) => (
        <li key={`${c.name}-${i}`} className="flex items-start justify-between gap-3">
          <span>{c.detail}</span>
          <button type="button" className="shrink-0 font-medium text-link underline underline-offset-2" onClick={() => showPart(document.getElementById(formId), c.name)} aria-label={`Show where to fix: ${c.detail}`}>
            Show
          </button>
        </li>
      ))}
    </ul>
  )
}
