// A bill the portal has and the books do not, on its way to the new-bill form. It travels in the browser's history state, not the
// address, because it names a party.

import type { GstInvoice } from '@/api/types'
import type { SalesSide } from '@/api/queries/gstSales'
import type { VoucherPrefill } from '@/features/bills/VoucherForm'
import type { VoucherKind } from '@/lib/vouchers'

export interface BillFromGst {
  kind: VoucherKind
  name: string
  gstin: string
  /** The client's own GSTIN the return is for. */
  own: string
  reference: string
  date: string | null
  /** Paise. */
  taxable: number
  igst: number
  cgst: number
  sgst: number
  cess: number
  /** Reverse charge: the GST is ours to pay, not the supplier's. */
  rcm: boolean
}

export const fromPurchase = (inv: GstInvoice, own: string): BillFromGst => ({
  // A supplier's credit note is booked as our debit note.
  kind: inv.section === 'CDN' ? 'DEBIT_NOTE' : 'PURCHASE', name: inv.supplier_name, gstin: inv.gstin, own, reference: inv.invoice_no, date: inv.invoice_date,
  taxable: inv.taxable_paise, igst: inv.igst_paise, cgst: inv.cgst_paise, sgst: inv.sgst_paise, cess: inv.cess_paise, rcm: inv.rcm,
})

export const fromSale = (side: SalesSide, party: string, creditNote: boolean, own: string): BillFromGst => ({
  kind: creditNote ? 'CREDIT_NOTE' : 'SALES', name: party, gstin: side.gstin ?? '', own, reference: side.number ?? '', date: side.date ?? null,
  // A credit note's amounts are negative in the reconciliation and positive on the note.
  taxable: Math.abs(side.taxable), igst: Math.abs(side.igst), cgst: Math.abs(side.cgst), sgst: Math.abs(side.sgst), cess: Math.abs(side.cess), rcm: false,
})

/** The form, filled in as far as the portal knows the bill. The party is found by its GSTIN, or added when the bill is saved. */
export const prefillFromGst = (from: BillFromGst, blank: VoucherPrefill): VoucherPrefill => ({
  ...blank, kind: from.kind, reference: from.reference, billDate: from.date, ownGstin: from.own, newParty: from.name || from.gstin ? { name: from.name || from.gstin, gstin: from.gstin } : undefined,
  taxablePaise: from.taxable, igstPaise: from.igst, cgstPaise: from.cgst, sgstPaise: from.sgst, cessPaise: from.cess, rcm: from.rcm,
})
