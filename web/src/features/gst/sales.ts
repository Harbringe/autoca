// Words and sums for the sales reconciliation. The server decides what each line is; nothing is compared here.

import type { SalesDecisionKind, SalesLine, SalesPeriod, SalesSide } from '@/api/queries/gstSales'
import { coverName } from './logic'

export type SalesStatus = SalesLine['status']

export const STATUS_LABEL: Record<SalesStatus, string> = {
  matched: 'Matched',
  differs: 'Different',
  buyer_differs: 'Buyer’s GSTIN differs',
  number_differs: 'Number differs',
  books_only: 'Not in the GSTR-1',
  portal_only: 'Only on the portal',
  other_period: 'In another period',
  amended_later: 'Amended since',
}

export const STATUS_TONE: Record<SalesStatus, string> = {
  matched: 'text-success',
  differs: 'text-destructive',
  buyer_differs: 'text-destructive',
  number_differs: 'text-warning',
  books_only: 'text-warning',
  portal_only: 'text-warning',
  other_period: 'text-heading',
  amended_later: 'text-success',
}

export const DECISION: Record<SalesDecisionKind, { label: string; hint: string }> = {
  amend: { label: 'Amend it in a later GSTR-1', hint: 'The return is wrong. Records that it will be amended; nothing is sent to the portal.' },
  add_later: { label: 'Add it in a later GSTR-1', hint: 'It was left out. Records that it will be reported later; nothing is sent to the portal.' },
  correct_3b: { label: 'Put it right in a later GSTR-3B', hint: 'The GSTR-3B is wrong. Records that the next one will carry the difference.' },
  fix_books: { label: 'Correct the books', hint: 'The return is right. The line stays open until the books agree.' },
  accept: { label: 'Leave it as it is', hint: 'Nothing to do. Say why in the note.' },
  note: { label: 'Only write a note', hint: 'Keeps a remark on the line. It still needs a decision.' },
}

const HEADS = ['igst', 'cgst', 'sgst', 'cess'] as const
export const taxOf = (side: SalesSide | null): number | null => (side ? HEADS.reduce((sum, head) => sum + side[head], 0) : null)

/** "October 2025", or a quarter's first and last month. */
export const periodLabel = (covers: string[]): string => coverName(`${covers[0]}-01`, `${covers[covers.length - 1]}-01`)

/** Where a period stands, in a few words, and whether a person is wanted. */
export function standing(p: SalesPeriod): { words: string; tone: 'neutral' | 'done' | 'attention' } {
  if (!p.fetched) return { words: 'Not fetched', tone: 'neutral' }
  if (p.status === 'signed_off') return p.changed_since_sign_off ? { words: 'Books changed since sign-off', tone: 'attention' } : { words: 'Signed off', tone: 'done' }
  if (!p.gstr1_filed) return { words: 'GSTR-1 not filed', tone: 'attention' }
  if (p.undecided > 0) return { words: `${p.undecided} to decide`, tone: 'attention' }
  return { words: 'Nothing to decide', tone: 'done' }
}
