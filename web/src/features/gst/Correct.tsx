// Correcting the books' side of a difference, from the difference. The server says how each line is corrected (`edit`): a row of an
// uploaded register is changed here, a booked bill on its own page, and a document only on the portal is added to the one or booked as
// the other. The portal's own figures are never changed.

import { useNavigate, useRouterState } from '@tanstack/react-router'
import { useState, type FormEvent } from 'react'
import { messageOf } from '@/api/errors'
import { useGstActions } from '@/api/queries/gst'
import type { GstCorrection, GstInvoice, GstReport } from '@/api/types'
import { Money } from '@/components/ca/Money'
import { Button } from '@/components/ui/button'
import { DateInput } from '@/components/ui/date-input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { formatDate, parseDate, parseRupees } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'
import type { BillFromGst } from './billFromGst'

const LABEL: Record<GstCorrection['how'], string> = { row: 'Edit', add_row: 'Add to register', bill: 'Edit bill', new_bill: 'Book it', entry: '', changed: '' }

/** Why a line has no button, for the ones a person would look for it on. */
export const WHY_NOT: Partial<Record<GstCorrection['how'], string>> = {
  entry: 'It is booked as a journal or a payment, not a bill. Change it in the Day Book, then take the register from the books again.',
  changed: 'This bill has changed in the books since. Take the register from the books again under Files and matching.',
}

/** What the button for a line says and does, or nothing where the person may not or cannot correct it. */
export function useCorrectBill(clientId: string) {
  const { can } = useSession()
  const navigate = useNavigate()
  const search = useRouterState({ select: (s) => s.location.search as Record<string, unknown> })
  const label = (way: GstCorrection | null | undefined): string => {
    if (!way) return ''
    return can(way.how === 'row' || way.how === 'add_row' ? 'gst.prepare' : 'journal.approve') ? LABEL[way.how] : ''
  }
  /** To the bill's own page, and back here once it is saved. `draft` fills in a bill the books do not have. */
  const openBill = (way: GstCorrection, draft: BillFromGst) => {
    const { refresh: _done, ...here } = search
    const back = new URLSearchParams(Object.entries(here).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)])).toString()
    void navigate({
      to: '/clients/$clientId/bills/$itemId' as never, params: { clientId, itemId: way.id ?? 'new' } as never,
      search: { ...(way.how === 'bill' ? { as: 'bill' } : { as: 'new', kind: draft.kind }), fy: here.fy, back, ...(way.run ? { run: way.run } : {}) } as never,
      state: (way.how === 'new_bill' ? { billFromGst: draft } : {}) as never,
    })
  }
  return { label, openBill }
}

/** The one GSTR-2B document still unmatched under this bill's number: most often the same bill, kept apart by a missing GSTIN. */
export function sameNumber(report: GstReport, book: GstInvoice | null): GstInvoice | null {
  if (!book) return null
  const plain = (n: string) => n.trim().toUpperCase()
  const found = report.groups.flatMap((g) => g.rows).filter((r) => !r.book && r.portal?.section === book.section && plain(r.portal.invoice_no) === plain(book.invoice_no))
  return found.length === 1 ? found[0]!.portal : null
}

const AMOUNTS = [['taxable_paise', 'Taxable value ₹'], ['igst_paise', 'IGST ₹'], ['cgst_paise', 'CGST ₹'], ['sgst_paise', 'SGST ₹'], ['cess_paise', 'Cess ₹']] as const
const TEXTS = [['supplier_name', 'Supplier'], ['gstin', 'GSTIN'], ['invoice_no', 'Bill no.'], ['invoice_date', 'Date']] as const
type Key = (typeof AMOUNTS)[number][0] | (typeof TEXTS)[number][0]

const typed = (inv: GstInvoice | null): Record<Key, string> => ({
  supplier_name: inv?.supplier_name ?? '', gstin: inv?.gstin ?? '', invoice_no: inv?.invoice_no ?? '', invoice_date: inv?.invoice_date ? formatDate(inv.invoice_date) : '',
  ...(Object.fromEntries(AMOUNTS.map(([k]) => [k, ((inv?.[k] ?? 0) / 100).toFixed(2)])) as Record<(typeof AMOUNTS)[number][0], string>),
})

/** One bill of the uploaded register, beside what GSTR-2B says of it. Saving changes the register here and matches again. */
export function RowDialog({ clientId, way, book, portal, onClose }: { clientId: string; way: GstCorrection; book: GstInvoice | null; portal: GstInvoice | null; onClose: () => void }) {
  const { changeRow } = useGstActions(clientId)
  const [form, setForm] = useState(() => typed(book ?? portal))
  const [errors, setErrors] = useState<Partial<Record<Key | 'root', string>>>({})
  const adding = way.how === 'add_row'
  const theirs = typed(portal)
  const set = (key: Key, value: string) => setForm((was) => ({ ...was, [key]: value }))

  async function save(e: FormEvent) {
    e.preventDefault()
    const found: typeof errors = {}
    const date = parseDate(form.invoice_date)
    if (!form.invoice_no.trim()) found.invoice_no = 'Enter the bill number.'
    if (!date) found.invoice_date = 'Enter a date as DD-MM-YYYY.'
    const paise = Object.fromEntries(AMOUNTS.map(([k]) => [k, form[k].trim() ? parseRupees(form[k]) : 0])) as Record<(typeof AMOUNTS)[number][0], number | null>
    for (const [k] of AMOUNTS) if (paise[k] === null || paise[k]! < 0) found[k] = 'Enter an amount, like 10,000.00.'
    setErrors(found)
    if (Object.keys(found).length || !way.run) return
    try {
      await changeRow.mutateAsync({
        runId: way.run, rowId: adding ? null : way.id,
        body: {
          supplier_name: form.supplier_name.trim(), gstin: form.gstin.trim().toUpperCase(), invoice_no: form.invoice_no.trim(), invoice_date: date!,
          ...(paise as Record<(typeof AMOUNTS)[number][0], number>), ...(adding ? { credit_note: portal?.section === 'CDN' } : {}),
        },
      })
      toast.success(adding ? 'Added to the register and matched again' : 'Corrected and matched again')
      onClose()
    } catch (err) {
      setErrors({ root: messageOf(err) })
    }
  }

  const line = (key: Key, label: string, money: boolean) => {
    const differs = !!portal && form[key].trim().toUpperCase() !== theirs[key].toUpperCase() && !(money && parseRupees(form[key] || '0') === portal[key as 'taxable_paise'])
    const field = {
      id: `row-${key}`, value: form[key], 'aria-label': label, 'aria-invalid': !!errors[key], 'aria-describedby': errors[key] ? `row-${key}-error` : undefined,
      onChange: (e: { target: { value: string } }) => set(key, e.target.value),
    }
    return (
      <tr key={key} className="border-b last:border-b-0">
        <th scope="row" className="px-3 py-1.5 text-left font-normal text-muted-foreground">{label}</th>
        <td className="px-3 py-1.5">
          {key === 'invoice_date' ? <DateInput {...field} /> : <Input {...field} className={money ? 'num text-right' : undefined} inputMode={money ? 'decimal' : undefined} maxLength={key === 'gstin' ? 15 : key === 'invoice_no' ? 64 : 255} />}
          {errors[key] && <p id={`row-${key}-error`} role="alert" className="mt-1 text-xs text-destructive">{errors[key]}</p>}
        </td>
        {portal && (
          <td className={`px-3 py-1.5 ${money ? 'num text-right' : ''} ${differs ? 'font-medium text-warning' : 'text-muted-foreground'}`}>
            {money ? <Money paise={portal[key as 'taxable_paise']} symbol={false} /> : theirs[key] || '–'}
          </td>
        )}
      </tr>
    )
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !changeRow.isPending && onClose()}>
      <DialogContent className="max-w-2xl" aria-describedby="row-about">
        <DialogHeader>
          <DialogTitle>{adding ? 'Add this bill to the register' : `Edit bill ${book?.invoice_no ?? ''}`}</DialogTitle>
          <DialogDescription id="row-about">
            This corrects the register in AutoCA only. Make the same change in Tally: uploading the register again replaces it.
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-3" noValidate onSubmit={(e) => void save(e)}>
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-sm">
              <thead className="border-b bg-surface-2 text-xs text-muted-foreground">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold"><span className="sr-only">Field</span></th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Register</th>
                  {portal && <th scope="col" className="px-3 py-2 text-left font-semibold">GSTR-2B</th>}
                </tr>
              </thead>
              <tbody>
                {TEXTS.map(([k, label]) => line(k, label, false))}
                {AMOUNTS.map(([k, label]) => line(k, label, true))}
              </tbody>
            </table>
          </div>
          {errors.root && <p role="alert" className="text-sm text-destructive">{errors.root}</p>}
          <DialogFooter>
            {portal && !adding && (
              <Button type="button" variant="ghost" className="mr-auto" onClick={() => setForm((was) => ({ ...theirs, supplier_name: was.supplier_name || theirs.supplier_name }))}>
                Copy GSTR-2B’s figures
              </Button>
            )}
            <Button type="button" variant="ghost" onClick={onClose} disabled={changeRow.isPending}>Cancel</Button>
            <Button type="submit" loading={changeRow.isPending}>{adding ? 'Add and match again' : 'Save and match again'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
