// One bill as a form: who and when at the top, its lines as a grid, what else it prints a page at a time, and what it comes to.
//
// It starts from what was read off the bill, or from the bill already booked. The figures printed on the bill stand until somebody
// changes a line (billLines.ts). The total is a preview worked out as you type (src/lib/vouchers.ts): the server re-does the arithmetic
// and is the authority, and what it refuses, it says in words that are shown as they are.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Plus, TriangleAlert, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { raw } from '@/api/client'
import { isApiError, messageOf } from '@/api/errors'
import { useItemLedgers, usePostBill, useReviseBill } from '@/api/queries/bills'
import { ledgers as ledgersQuery, parties as partiesQuery } from '@/api/queries/books'
import { clientDetail, useInvalidateClient, V1 } from '@/api/queries/clients'
import { gstRegistrations } from '@/api/queries/gst'
import { stockItems } from '@/api/queries/stockItems'
import { voucherClasses } from '@/api/queries/voucherClasses'
import type { BillCreateRequest, Party } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Checkbox, Select } from '@/components/ui/controls'
import { DateInput } from '@/components/ui/date-input'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { AddGstinDialog } from '@/features/gst/ClientGst'
import { LedgerPicker, usableLedgers } from '@/features/review/LedgerPicker'
import { advanceOnEnter } from '@/lib/enterToAdvance'
import { formatDate, formatPaise, parseDate, parseRupees } from '@/lib/format'
import { normaliseName, sameBusiness, sharesAWord } from '@/lib/names'
import { toast } from '@/lib/toast'
import { isPurchaseSide, NOT_A_HEAD, previewVoucher, rolesFor, suggestedHeadGroup, tdsOn, VOUCHER_KINDS, type VoucherKind } from '@/lib/vouchers'
import { useSession } from '@/session/session'
import { BillDetailsPanel, BOOKS } from './BillDetailsPanel'
import { BillTotals, type ChargeKey, type TaxKey } from './BillTotals'
import { detailsToSend, detailsToShow } from './billDetails'
import { blankLine, changeOf, editedLine, linesTax, lineToSend, type ReadItem } from './billLines'
import { onSide } from '@/features/purchases/model'
import { ItemsGrid } from './ItemsGrid'
import { NameCheck } from './NameCheck'
import { PartyPanel, type MatchedHow } from './PartyPanel'

interface Head {
  key: number
  ledger: string | null
  amount: string
  /** What the line was on the invoice, when it came from one. */
  description?: string
}

/** One side of the invoice, as printed. */
export interface PartyFacts {
  name: string
  gstin: string
  /** The name in its own script, when the bill is not in English. */
  original?: string
  address?: string
}

/** What was read that bears on how the bill is booked, besides its own fields. */
export interface ReceiptFacts {
  seller?: PartyFacts
  buyer?: PartyFacts
  /** The party the bill was taken for, and how it was told. */
  matched?: { id: string; name: string; gstin: string; how: MatchedHow }
  /** The name at the head of the bill is written by hand, not printed. */
  handwritten?: boolean
  /** Why the kind was suggested, when only the names could say. */
  kindReason?: string
  /** The GSTIN on the client's side of the invoice, to add under GST. */
  ownGstinGuess?: string
  paymentMode?: string
  currency?: string
  reverseCharge?: boolean
  /** The bill has no value before GST, so its lines were added up. */
  valueFrom?: 'lines' | 'total'
  /** The GST rate its tax comes to, when that is not a usual one. */
  oddRate?: number
  /** Values the reader saw but could not use, with why, so a blank field is not a mystery. */
  rejected?: { field: string; value: string; why: string }[]
}

/** The charges a bill prints beside its value and tax, in paise. */
export type Charges = Partial<Record<ChargeKey, number | null>>

/** What an uploaded invoice was read as, or what a booked bill has, to start the form from. The person still confirms every field. */
export interface VoucherPrefill {
  kind: VoucherKind
  /** Neither the GSTINs nor the names say whether this is a purchase or a sale: the person must choose. */
  kindUnsure?: boolean
  /** The GSTIN printed on the client's own side of the invoice, to start the form with. */
  ownGstin?: string
  /** A narration worked out from what was read; the person may change it. */
  narration?: string
  partyId?: string
  newParty?: { name: string; gstin: string }
  reference: string
  /** ISO date. */
  billDate?: string | null
  taxablePaise?: number | null
  cgstPaise: number
  sgstPaise: number
  igstPaise: number
  cessPaise: number
  roundOffPaise: number
  charges?: Charges
  tdsSection?: string
  rcm?: boolean
  /** The total the bill prints, to check the form against. */
  printedTotal?: number | null
  /** The stored invoice file this voucher is being booked from, so it is attached and its reading closed. */
  document?: string
  /** Set to change a bill already booked: the form starts from it and saving replaces it. */
  reviseBill?: string
  /** The ledger the taxable value went to, when changing a booked bill. */
  headLedger?: string
  /** The ledgers and amounts, when a booked bill's value is split over several. */
  heads?: { ledger: string; paise: number }[]
  /** False when a booked bill was posted without a ledger per item, so changing it does not start doing that. */
  itemwise?: boolean
  /** ISO date the invoice says payment is due. */
  dueDate?: string | null
  items?: ReadItem[]
  /** Everything else the bill prints, under the names it is kept by. */
  details?: Record<string, unknown>
  facts?: ReceiptFacts
}

/** Printed lines are each rounded, so they can miss the taxable value by a paisa or two; the server takes that up on the largest line. */
const ITEM_ROUNDING_PAISE = 5
const NEW_PARTY = '__new__'
const CHARGES_IN_TOTAL = ['freight', 'hamali', 'insurance', 'other'] as const

const FIELD_NAMES: Record<string, string> = {
  supplier_gstin: 'Supplier GSTIN', buyer_gstin: 'Buyer GSTIN', supplier_pan: 'Supplier PAN', buyer_pan: 'Buyer PAN', invoice_date: 'Invoice date',
  due_date: 'Due date', payment_mode: 'Payment mode', currency: 'Currency', document_type: 'Document type', ack_date: 'Ack date', po_date: 'PO date', bank_ifsc: 'IFSC',
}

/** The client's party this invoice names, if exactly one fits: the same GSTIN, else the same name, else the same business. */
function findParty(parties: Party[], name: string, gstin: string): Party | undefined {
  const wanted = normaliseName(name).toLowerCase()
  const byGstin = gstin ? parties.filter((p) => (p.gstin ?? '').toUpperCase() === gstin.toUpperCase()) : []
  if (byGstin.length === 1) return byGstin[0]
  if (!wanted) return undefined
  const byName = parties.filter((p) => normaliseName(p.canonical_name).toLowerCase() === wanted)
  if (byName.length === 1) return byName[0]
  const alike = parties.filter((p) => sameBusiness(p.canonical_name, name))
  return alike.length === 1 ? alike[0] : undefined
}

const asRupees = (paise: number | null | undefined) => (paise ? (paise / 100).toFixed(2) : '')
let nextKey = 1
const blankHead = (): Head => ({ key: nextKey++, ledger: null, amount: '' })
const CHARGE_LINE: Record<(typeof CHARGES_IN_TOTAL)[number], string> = { freight: 'Freight', hamali: 'Hamali', insurance: 'Insurance', other: 'Other charges' }

/** A typed rupee amount: empty is zero, anything that is not an amount is flagged rather than guessed. */
function amountOf(text: string): { paise: number; ok: boolean } {
  if (!text.trim()) return { paise: 0, ok: true }
  const paise = parseRupees(text)
  return paise === null ? { paise: 0, ok: false } : { paise, ok: true }
}

const plus = (text: string, paise: number) => asRupees(Math.max(0, amountOf(text).paise + paise))

export function VoucherForm({
  clientId,
  onClose,
  initialKind = 'PURCHASE',
  prefill,
  formId,
  onReadAgain,
  readingAgain,
}: {
  clientId: string
  /** Called after it is booked. */
  onClose: () => void
  initialKind?: VoucherKind
  prefill?: VoucherPrefill
  /** The page's Save button submits the form by this id. */
  formId?: string
  /** Offered where no lines were read: read the stored file again with the current reader. */
  onReadAgain?: () => void
  readingAgain?: boolean
}) {
  const parties = useQuery(partiesQuery(clientId))
  const ledgers = useQuery(ledgersQuery(clientId))
  const products = useQuery(stockItems(clientId))
  const classes = useQuery(voucherClasses(clientId))
  const clientQuery = useQuery(clientDetail(clientId))
  const post = usePostBill(clientId)
  const revise = useReviseBill(clientId)
  const invalidate = useInvalidateClient(clientId)
  const { can } = useSession()

  const [kind, setKind] = useState<VoucherKind>(prefill?.kind ?? initialKind)
  const [kindChosen, setKindChosen] = useState(!prefill?.kindUnsure)
  const [partyId, setPartyId] = useState(prefill?.partyId ?? '')
  const [nameChecked, setNameChecked] = useState(false)
  const [newParty, setNewParty] = useState<{ name: string; gstin: string } | null>(prefill?.newParty ?? null)
  const [matchedNote, setMatchedNote] = useState('')
  const [reference, setReference] = useState(prefill?.reference ?? '')
  const [billDate, setBillDate] = useState(() => formatDate(prefill?.billDate ?? new Date().toISOString().slice(0, 10)))
  const [heads, setHeads] = useState<Head[]>(() =>
    prefill?.heads
      ? prefill.heads.map((h) => ({ ...blankHead(), ledger: h.ledger, amount: asRupees(h.paise) }))
      : [{ ...blankHead(), ledger: prefill?.headLedger ?? null, amount: asRupees(prefill?.taxablePaise) }],
  )
  const [items, setItems] = useState<ReadItem[]>(() => prefill?.items ?? [])
  const [details, setDetails] = useState(() => detailsToShow({ ...prefill?.details, due_date: prefill?.dueDate ?? '' }))
  const [tax, setTax] = useState<Record<TaxKey, string>>({
    cgst: asRupees(prefill?.cgstPaise),
    sgst: asRupees(prefill?.sgstPaise),
    igst: asRupees(prefill?.igstPaise),
    cess: asRupees(prefill?.cessPaise),
  })
  const [typedCharges, setCharges] = useState<Record<ChargeKey, string>>(() => {
    const from = prefill?.charges ?? {}
    return {
      freight: asRupees(from.freight), hamali: asRupees(from.hamali), insurance: asRupees(from.insurance), other: asRupees(from.other),
      tcs: asRupees(from.tcs), discount: asRupees(from.discount), tds: asRupees(from.tds),
    }
  })
  const [roundText, setRoundText] = useState(prefill?.roundOffPaise ? (prefill.roundOffPaise / 100).toFixed(2) : '')
  // Printed or typed, the rounding stands. Once a line or a charge is changed it is worked out, to the nearest rupee, as bills do.
  const [roundBy, setRoundBy] = useState<'bill' | 'person' | 'sum'>('bill')
  // Until a person chooses, the section kept for the party.
  const [tdsChoice, setTdsSection] = useState<string | null>(prefill?.tdsSection || null)
  const [tdsRate, setTdsRate] = useState<number | null>(null)
  const [rcm, setRcm] = useState(prefill?.rcm ?? false)
  const [narration, setNarration] = useState(prefill?.narration ?? '')
  // Where the money went: null until a person chooses, so a bill read as paid in cash starts on the cash ledger.
  const [paidChoice, setPaidFrom] = useState<string | null>(null)
  const [itemwiseOff, setItemwiseOff] = useState(prefill?.itemwise === false)
  const [ownGstin, setOwnGstin] = useState(prefill?.ownGstin ?? '')
  const [addingGstin, setAddingGstin] = useState(false)
  // A voucher class fills in the head ledger and, from the taxable value, the GST at its rate (half CGST, half SGST); tax the person
  // typed themselves is never overwritten.
  const [classRate, setClassRate] = useState<number | null>(null)
  const [taxTouched, setTaxTouched] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [goTo, setGoTo] = useState<{ page: string } | null>(null)
  const [saving, setSaving] = useState(false)
  const [addingParty, setAddingParty] = useState(false)
  const queryClient = useQueryClient()

  const facts = prefill?.facts
  const purchaseSide = isPurchaseSide(kind)
  const purchase = kind === 'PURCHASE'
  const partyLabel = purchaseSide ? 'Supplier' : 'Customer'
  const counterFacts = purchaseSide ? facts?.seller : facts?.buyer
  const ownFacts = purchaseSide ? facts?.buyer : facts?.seller

  const cash = (ledgers.data ?? []).find((l) => l.group === 'CASH')?.id ?? ''
  const paidFrom = paidChoice ?? (facts?.paymentMode === 'cash' && !prefill?.reviseBill ? cash : '')

  // The client's own GSTINs, to choose from. A role that cannot see GST keeps the plain box.
  const canSeeGst = can('gst.view')
  const registrations = useQuery({ ...gstRegistrations(clientId), enabled: canSeeGst })
  const ownGstins = registrations.data ?? []
  const ownOnRecord = ownGstins.some((r) => r.gstin === ownGstin.trim().toUpperCase())
  // A client with one GSTIN has only that one to be: it is filled in when the invoice did not name another.
  useEffect(() => {
    if (!ownGstin.trim() && ownGstins.length === 1) setOwnGstin(ownGstins[0]!.gstin)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ownGstins.length])

  const suitable = useMemo(
    () =>
      (parties.data ?? [])
        .filter((p) => p.is_active && rolesFor(kind).includes(p.role as string))
        .sort((a, b) => a.canonical_name.localeCompare(b.canonical_name)),
    [parties.data, kind],
  )
  const headLedgers = useMemo(() => usableLedgers(ledgers.data).filter((l) => !NOT_A_HEAD.has(l.group ?? '')), [ledgers.data])

  // ---- The figures ------------------------------------------------------------------------------------------------------------------

  const headAmounts = heads.map((h) => amountOf(h.amount))
  const headsTotal = headAmounts.reduce((sum, h) => sum + h.paise, 0)
  // TDS chosen by its rate follows the value before GST; an amount typed stands.
  const charges = tdsRate == null ? typedCharges : { ...typedCharges, tds: asRupees(tdsOn(headsTotal, tdsRate)) }
  const partyRecord = (parties.data ?? []).find((p) => p.id === partyId)
  const tdsSection = tdsChoice ?? (prefill?.reviseBill && purchase ? '' : (partyRecord?.tds_section ?? ''))
  const taxAmounts = { cgst: amountOf(tax.cgst), sgst: amountOf(tax.sgst), igst: amountOf(tax.igst), cess: amountOf(tax.cess) }
  const chargeAmounts = Object.fromEntries(Object.entries(charges).map(([key, text]) => [key, amountOf(text)])) as Record<ChargeKey, { paise: number; ok: boolean }>
  const taxTotal = Object.values(taxAmounts).reduce((sum, t) => sum + t.paise, 0)
  const otherCharges = purchase ? CHARGES_IN_TOTAL.reduce((sum, key) => sum + chargeAmounts[key].paise, 0) : 0
  const tcs = purchase ? chargeAmounts.tcs.paise : 0
  const tds = purchase ? chargeAmounts.tds.paise : 0
  const beforeRounding = headsTotal + taxTotal + otherCharges + tcs
  const nearestRupee = Math.round(beforeRounding / 100) * 100 - beforeRounding
  const roundOff = roundBy === 'sum' ? (nearestRupee ? (nearestRupee / 100).toFixed(2) : '') : roundText
  const roundAmount = amountOf(roundOff)
  const billTotal = beforeRounding + roundAmount.paise

  const unreadable = [...headAmounts, ...Object.values(taxAmounts), ...Object.values(chargeAmounts), roundAmount].some((a) => !a.ok)
  // Only the lines something has been typed on, so an empty form shows no complaint.
  const typedHeads = headAmounts.map((a) => a.paise).filter((_, i) => (heads[i]?.amount.trim() ?? '') !== '')
  const preview = previewVoucher(kind, {
    heads: typedHeads,
    cgst: taxAmounts.cgst.paise,
    sgst: taxAmounts.sgst.paise,
    igst: taxAmounts.igst.paise,
    cess: taxAmounts.cess.paise,
    roundOff: roundAmount.paise,
    tds,
    rcm: purchase && rcm,
    tcs,
    otherCharges,
  })

  const itemsSum = items.reduce((sum, i) => sum + (i.amount_paise ?? 0), 0)
  const itemsTie = Math.abs(itemsSum - headsTotal) <= ITEM_ROUNDING_PAISE
  const allPriced = items.length > 0 && items.every((i) => i.amount_paise != null)
  // Each line to its own ledger: on unless switched off, and only where the lines are all there and add up to what the form is booking
  // (to a few paise of rounding; the server puts that on the largest line). Otherwise the one general ledger.
  const canItemwise = allPriced && itemsTie && items.some((i) => i.description.trim())
  const itemwise = !itemwiseOff && canItemwise

  const partyGstin = partyRecord?.gstin || newParty?.gstin || ''
  const interState =
    taxAmounts.igst.paise > 0 ||
    (!taxAmounts.cgst.paise && !taxAmounts.sgst.paise && !!partyGstin && !!ownGstin.trim() && partyGstin.slice(0, 2) !== ownGstin.trim().slice(0, 2))

  /** Lines changed by the person: the bill's value and tax move by the difference, when the lines are what its value is made of. */
  /** On a bill other than a purchase, charges are part of the value: they go to the first head, and a line of their own when there are lines. */
  function chargesIntoValue() {
    const moved = CHARGES_IN_TOTAL.filter((key) => chargeAmounts[key].ok && chargeAmounts[key].paise > 0)
    const sum = moved.reduce((total, key) => total + chargeAmounts[key].paise, 0)
    if (!sum) return
    setHeads(heads.map((h, i) => (i === 0 ? { ...h, amount: asRupees(amountOf(h.amount).paise + sum) } : h)))
    if (items.length) setItems([...items, ...moved.map((key) => ({ ...blankLine(), description: CHARGE_LINE[key], amount_paise: chargeAmounts[key].paise }))])
    setCharges({ ...typedCharges, ...Object.fromEntries(moved.map((key) => [key, ''])) })
  }

  function changeLines(next: ReadItem[], rateTyped = false) {
    const by = changeOf(items, next, interState)
    const rated = linesTax(items, interState)
    setItems(next)
    // With no value yet, the lines are it.
    const followed = heads.length === 1 && (itemsTie || !headsTotal)
    if (followed && !headsTotal) by.taxable = next.reduce((sum, i) => sum + (i.amount_paise ?? 0), 0)
    if (followed && rateTyped) {
      // A GST rate somebody typed is the bill's: with no tax yet it makes it, and tax already there that the rates did not make stands.
      if (!taxTotal) {
        const made = linesTax(next, interState)
        setTax({ ...tax, cgst: asRupees(made.cgst), sgst: asRupees(made.sgst), igst: asRupees(made.igst) })
        if (roundBy === 'bill') setRoundBy('sum')
        return
      }
      if (Math.abs(rated.cgst + rated.sgst + rated.igst - taxTotal) > 100) return
    }
    if (!followed || !(by.taxable || by.cgst || by.sgst || by.igst)) return
    setHeads(heads.map((h) => ({ ...h, amount: asRupees(Math.max(0, headsTotal + by.taxable)) })))
    // A bill that prints no tax is not given any because its product usually has some.
    if (taxTotal > 0 || (!prefill?.document && !prefill?.reviseBill)) {
      setTax({ ...tax, cgst: plus(tax.cgst, by.cgst), sgst: plus(tax.sgst, by.sgst), igst: plus(tax.igst, by.igst) })
    }
    if (roundBy === 'bill') setRoundBy('sum')
  }

  // ---- Voucher class ------------------------------------------------------------------------------------------------------------------

  useEffect(() => {
    if (classRate == null || taxTouched || headsTotal <= 0) return
    const half = asRupees(Math.round((headsTotal * classRate) / 200))
    setTax((t) => (t.cgst === half && t.sgst === half && !t.igst ? t : { ...t, cgst: half, sgst: half, igst: '' }))
  }, [classRate, taxTouched, headsTotal])
  const kindName = kind === 'SALES' ? 'Sales' : kind === 'PURCHASE' ? 'Purchase' : null
  const kindClasses = (classes.data ?? []).filter((c) => c.voucher_type === kindName)
  function chooseClass(id: string) {
    const chosen = kindClasses.find((c) => c.id === id)
    if (!chosen) return setClassRate(null)
    setHeads((hs) => hs.map((h, i) => (i === 0 ? { ...h, ledger: chosen.head_ledger } : h)))
    setClassRate(chosen.gst_rate ? Number(chosen.gst_rate) : null)
    setTaxTouched(false)
  }

  // ---- Who it is with -----------------------------------------------------------------------------------------------------------------

  function changeKind(next: VoucherKind) {
    setKind(next)
    setKindChosen(true)
    setPartyId('')
    setRcm(false)
    setCharges((c) => ({ ...c, tds: '' }))
    setTdsSection(null)
    setTdsRate(null)
    setNewParty(null)
    setMatchedNote('')
    setErrors({})
    // With no ledger chosen yet (the type was not known), start from the standard one for the type now chosen.
    const standard = headLedgers.find((l) => l.name === (next === 'SALES' ? 'Sales' : 'Purchases') && l.status === 'ACTIVE')?.id
    // One that belongs to the other side (a sales ledger, now that it is a purchase) is put right the same way.
    const misplaced = (id: string) => headLedgers.some((l) => l.id === id && !onSide(l, isPurchaseSide(next)))
    setHeads((current) => current.map((h, i) => ((i === 0 && !h.ledger && !kindChosen && standard) || (h.ledger && misplaced(h.ledger)) ? { ...h, ledger: standard ?? null } : h)))
    // The invoice says who is on its other side; now the type is known, start the party from that.
    const named = isPurchaseSide(next) ? facts?.seller : facts?.buyer
    if (!named?.name && !named?.gstin) return
    const found = findParty((parties.data ?? []).filter((p) => p.is_active && rolesFor(next).includes(p.role as string)), named.name, named.gstin)
    if (found) {
      setPartyId(found.id)
      setMatchedNote(`Matched to ${normaliseName(found.canonical_name)}, already on file.`)
    } else if (named.name) setNewParty({ name: normaliseName(named.name), gstin: named.gstin })
  }

  // A new party named on the invoice that the client already has under the same business name is that party: select it
  // instead of offering to add a second one. Once, when the parties arrive; after that the person is in charge.
  const autoMatched = useRef(false)
  useEffect(() => {
    if (autoMatched.current || !parties.data || partyId || !newParty?.name.trim()) return
    autoMatched.current = true
    const found = findParty(suitable, newParty.name, newParty.gstin)
    if (found) {
      setPartyId(found.id)
      setNewParty(null)
      setMatchedNote(`Matched to ${normaliseName(found.canonical_name)}, already on file.`)
    }
  }, [parties.data, suitable, partyId, newParty])

  // The party is on file on the other side (a supplier now being sold to, say): offered as both, never added a second time.
  const otherSide = useMemo(() => {
    if (partyId) return partyRecord && !rolesFor(kind).includes(partyRecord.role as string) ? partyRecord : undefined
    if (!newParty?.name.trim()) return undefined
    return findParty((parties.data ?? []).filter((p) => p.is_active && !rolesFor(kind).includes(p.role as string)), newParty.name, newParty.gstin)
  }, [partyId, partyRecord, newParty, parties.data, kind])
  const [makingBoth, setMakingBoth] = useState(false)
  async function makeBoth(party: Party) {
    setMakingBoth(true)
    try {
      showParty(await raw.patch<Party>(`${V1}/clients/${clientId}/parties/${party.id}/`, { role: 'BOTH', expected_version: party.version }))
      setPartyId(party.id)
      setNewParty(null)
      setMatchedNote(`${normaliseName(party.canonical_name)} is now both a supplier and a customer.`)
    } catch (e) {
      toast.error(messageOf(e))
    } finally {
      setMakingBoth(false)
    }
  }

  // A party picked because its name is only close to the one read is said, never taken silently.
  const readName = counterFacts?.name ?? ''
  const picked = partyId && partyId === prefill?.partyId ? (parties.data ?? []).find((p) => p.id === partyId) : undefined
  const similar = picked && readName && normaliseName(picked.canonical_name).toLowerCase() !== normaliseName(readName).toLowerCase() ? { party: picked.canonical_name, read: normaliseName(readName) } : null

  const nameByHand = !prefill?.reviseBill && !!counterFacts?.name && (!!facts?.handwritten || !!counterFacts.original)

  // Once the name is confirmed, it takes the place of the misread one wherever the form carried it: the narration, the details, and a
  // bill number made from the name because none was written.
  const nameInForm = useRef(prefill?.newParty?.name ?? '')
  function confirmName(checked: boolean) {
    setNameChecked(checked)
    const [was, now] = [nameInForm.current, newParty?.name.trim() ?? '']
    if (!checked || !now || !was || was === now) return
    nameInForm.current = now
    const firstWord = (name: string) => (/[A-Za-z]+/.exec(name)?.[0] ?? '').toUpperCase()
    const side = purchaseSide ? 'supplier_name' : 'buyer_name'
    setNarration((text) => text.replace(was, () => now))
    setDetails((all) => (all[side] === was ? { ...all, [side]: now } : all))
    if (firstWord(was) && firstWord(now)) setReference((no) => (/^CS-\d{6}-/.test(no) && no.endsWith(`-${firstWord(was)}`) ? no.slice(0, -firstWord(was).length) + firstWord(now) : no))
  }

  /** The new party's own Save: puts them on file now, before the bill is. */
  async function saveParty() {
    const found: Record<string, string> = {}
    if (!kindChosen) found.kind = 'Say whether this is a purchase or a sale.'
    if (!newParty?.name.trim()) found.newPartyName = `Enter the ${partyLabel.toLowerCase()}’s name.`
    else if (nameByHand && !nameChecked) found.nameCheck = 'Compare the name with the bill, then tick this.'
    setErrors(found)
    if (Object.keys(found).length) return
    setAddingParty(true)
    try {
      await createParty()
    } finally {
      setAddingParty(false)
    }
  }

  /** A party just saved, in the list at once; everything else refreshes behind it. */
  function showParty(saved: Party) {
    queryClient.setQueryData(partiesQuery(clientId).queryKey, (list: Party[] | undefined) => list && [...list.filter((p) => p.id !== saved.id), saved])
    void invalidate()
  }

  /** On a sale the section belongs to the customer: their receipts are looked for less the tax it allows. */
  async function keepCustomersTds(id: string) {
    if (kind !== 'SALES' || tdsChoice == null || !partyRecord || tdsChoice === (partyRecord.tds_section ?? '')) return
    showParty(await raw.patch<Party>(`${V1}/clients/${clientId}/parties/${id}/`, { tds_section: tdsChoice, expected_version: partyRecord.version }))
  }

  async function createParty(): Promise<string | undefined> {
    if (!newParty) return undefined
    try {
      const made = await raw.post<Party>(`${V1}/clients/${clientId}/parties/`, {
        canonical_name: newParty.name.trim(),
        role: purchaseSide ? 'VENDOR' : 'CUSTOMER',
        gstin: newParty.gstin.trim().toUpperCase(),
        ...(kind === 'SALES' && tdsChoice ? { tds_section: tdsChoice } : {}),
      })
      showParty(made)
      setPartyId(made.id)
      setNewParty(null)
      toast.success(`${made.canonical_name} added`)
      return made.id
    } catch (e) {
      const next: Record<string, string> = {}
      if (isApiError(e) && Object.keys(e.fields).length) {
        for (const [name, messages] of Object.entries(e.fields)) next[name === 'canonical_name' ? 'newPartyName' : name === 'gstin' ? 'newPartyGstin' : name] = messages[0] ?? ''
      } else next.root = messageOf(e)
      setErrors((current) => ({ ...current, ...next }))
    }
  }

  // ---- Ledgers for the lines ------------------------------------------------------------------------------------------------------------

  const itemLedgers = useItemLedgers(clientId)
  /** One row per line, each already in the ledger of its own: the product's ledger is found, or opened, and put in. */
  async function splitByLines() {
    const fallback = heads[0]?.ledger ?? null
    try {
      const made = await itemLedgers.mutateAsync({
        kind: kind as 'PURCHASE' | 'SALES' | 'DEBIT_NOTE' | 'CREDIT_NOTE',
        items: items.map((i) => ({ description: i.description, unit: i.unit ?? '', hsn_sac: (i.hsn_sac ?? '').replace(/\D/g, '').slice(0, 8) })),
      })
      setHeads(items.map((i, n) => ({ ...blankHead(), ledger: made.ledgers[n]?.ledger ?? fallback, amount: asRupees(i.amount_paise), description: i.description })))
      const opened = made.ledgers.filter((l) => l.created).length
      toast.success(`Each line is in a ledger of its own${opened ? `; ${opened} new ${opened === 1 ? 'ledger was' : 'ledgers were'} opened` : ''}`)
    } catch (error) {
      toast.error('The ledgers for the lines could not be set up', { description: messageOf(error) })
    }
  }

  // ---- Saving -----------------------------------------------------------------------------------------------------------------------------

  async function submit() {
    const found: Record<string, string> = {}
    const iso = parseDate(billDate)
    const dueText = (details.due_date ?? '').trim()
    const due = dueText ? parseDate(dueText) : null
    if (!kindChosen) found.kind = 'Say whether this is a purchase or a sale.'
    // A new name typed or read into the form is added when the voucher is saved; no separate step is needed.
    const addingParty = !partyId && !!newParty?.name.trim()
    if (addingParty && nameByHand && !nameChecked) found.nameCheck = 'Compare the name with the bill, then tick this.'
    if (!partyId && !addingParty) found.party = purchaseSide ? 'Choose the supplier.' : 'Choose the customer.'
    if (!reference.trim()) found.reference = 'Enter the invoice number as printed.'
    if (!iso) found.bill_date = 'Enter a date as DD-MM-YYYY, for example 01-10-2025.'
    if (dueText && !due) found.due_date = 'Enter a date as DD-MM-YYYY.'
    heads.forEach((h, i) => {
      if (!h.ledger) found[`head-${h.key}-ledger`] = 'Choose where this goes.'
      if (!headAmounts[i]?.ok || !h.amount.trim()) found[`head-${h.key}-amount`] = 'Enter the taxable value, like 10,000.00.'
    })
    if (purchase && tds && !tdsSection) found.root = 'Choose the section the TDS is deducted under.'
    if (unreadable) found.root = 'One of the amounts is not a number. Use rupees and at most two decimals, like 1,18,000.50.'
    if (!Object.keys(found).length && preview.error) found.root = preview.error
    setErrors(found)
    if (Object.keys(found).length) {
      if (found.due_date) setGoTo({ page: 'Payment' })
      else if (items.length && Object.keys(found).some((name) => name.startsWith('head-'))) setGoTo({ page: BOOKS })
      return
    }

    const party = addingParty ? await createParty() : partyId
    if (!party) return

    const body: BillCreateRequest = {
      kind,
      party,
      reference: reference.trim(),
      bill_date: iso!,
      due_date: due,
      heads: heads.map((h, i) => ({ ledger: h.ledger!, amount_paise: headAmounts[i]?.paise ?? 0 })),
      cgst_paise: taxAmounts.cgst.paise,
      sgst_paise: taxAmounts.sgst.paise,
      igst_paise: taxAmounts.igst.paise,
      cess_paise: taxAmounts.cess.paise,
      round_off_paise: roundAmount.paise,
      tds_paise: tds,
      tds_section: (tds ? tdsSection : '') as BillCreateRequest['tds_section'],
      tcs_paise: tcs,
      other_charges_paise: otherCharges,
      rcm: purchase && rcm,
      narration: narration.trim() || heads.map((h) => h.description?.trim()).filter(Boolean).join('; ').slice(0, 200),
      own_gstin: ownGstin.trim().toUpperCase(),
      items: items.filter((i) => i.description.trim()).map(lineToSend),
      details: {
        ...detailsToSend(details),
        ...(ownGstin.trim() ? { [purchaseSide ? 'buyer_gstin' : 'supplier_gstin']: ownGstin.trim().toUpperCase() } : {}),
        discount_paise: chargeAmounts.discount.paise || null,
        freight_paise: chargeAmounts.freight.paise || null,
        hamali_paise: chargeAmounts.hamali.paise || null,
        insurance_paise: chargeAmounts.insurance.paise || null,
        other_charges_paise: chargeAmounts.other.paise || null,
        tcs_paise: chargeAmounts.tcs.paise || null,
      },
      document: prefill?.document ?? null,
      itemwise,
      paid_from: !prefill?.reviseBill && paidFrom && (kind === 'PURCHASE' || kind === 'SALES') ? paidFrom : null,
    }
    setSaving(true)
    try {
      await keepCustomersTds(party)
      const made = prefill?.reviseBill ? await revise.mutateAsync({ id: prefill.reviseBill, body }) : await post.mutateAsync(body)
      toast.success(`${made.voucher_type} No. ${made.entry_no} ${prefill?.reviseBill ? 'changed' : 'booked'} · ${made.reference}`)
      onClose()
    } catch (e) {
      const next: Record<string, string> = {}
      if (isApiError(e) && Object.keys(e.fields).length) {
        for (const [name, messages] of Object.entries(e.fields)) next[name] = messages[0] ?? ''
        next.root ??= 'The server did not accept some of the fields; see below.'
      } else next.root = messageOf(e)
      setErrors(next)
    } finally {
      setSaving(false)
    }
  }

  // ---- The screen --------------------------------------------------------------------------------------------------------------------------

  const clientName = normaliseName(clientQuery.data?.name ?? '')
  // The client is known by its filed name and by the name it trades under.
  const ourNames = [clientName, normaliseName(clientQuery.data?.trade_name ?? '')].filter(Boolean)
  const notes: string[] = []
  if (facts?.kindReason && !prefill?.reviseBill) notes.push(`${facts.kindReason} Check the type of bill.`)
  if (ownFacts?.name && clientName && !ourNames.some((n) => sharesAWord(ownFacts.name, n))) {
    notes.push(
      `This bill names “${normaliseName(ownFacts.name)}” as the ${purchaseSide ? 'buyer' : 'seller'}, not ${clientName}. ` +
        (purchaseSide ? `If ${clientName} sold to them, this is a sale.` : `If ${clientName} bought from them, this is a purchase.`) +
        ' Otherwise check it is the right client’s invoice.',
    )
  }
  if (facts?.oddRate) notes.push(`The tax comes to ${facts.oddRate}% of the value, which is not a usual GST rate. Check the tax and the rate on each line.`)
  if (facts?.valueFrom) notes.push(`The bill shows no value before GST, so ${facts.valueFrom === 'total' ? 'it is the total less the GST' : 'its lines were added up'}. Check it against the bill.`)
  if (purchase && !prefill?.reviseBill && partyRecord?.tds_section && !tds) notes.push(`TDS under ${partyRecord.tds_section} usually applies to ${normaliseName(partyRecord.canonical_name)}. Enter it under Totals if it does here.`)
  if (facts?.ownGstinGuess) notes.push(`The client’s side shows GSTIN ${facts.ownGstinGuess}. Add it under GST and every file is told apart exactly.`)
  if (facts?.reverseCharge && purchase && !rcm) notes.push('The bill says reverse charge applies. Tick it under Books if it does.')
  if (facts?.currency && facts.currency !== 'INR') notes.push(`The receipt is in ${facts.currency}. Vouchers are booked in rupees: enter the rupee amounts.`)
  const unbookedCharges = purchase ? 0 : CHARGES_IN_TOTAL.reduce((sum, key) => sum + chargeAmounts[key].paise, 0)
  if (!purchase && chargeAmounts.tcs.paise) {
    notes.push(`The bill prints ${formatPaise(chargeAmounts.tcs.paise)} of TCS. TCS is booked on purchases only for now: enter the TCS collected as a journal.`)
  }
  for (const r of facts?.rejected ?? []) notes.push(`${FIELD_NAMES[r.field] ?? r.field.replaceAll('_', ' ')}: the reader saw “${r.value}”, which ${r.why}. It was left out; check the receipt.`)

  const printed = prefill?.printedTotal
  const off = printed != null ? billTotal - printed : 0

  const headRows = (
    <fieldset className="grid gap-3">
      <legend className="sr-only">What it is for, before GST</legend>
      {heads.map((head, index) => (
        <div key={head.key} className="grid items-start gap-2 @xl:grid-cols-[minmax(0,1fr)_10rem_auto]">
          <div>
            <LedgerPicker
              clientId={clientId}
              ledgers={headLedgers}
              value={head.ledger}
              onChange={(id) => setHeads(heads.map((h) => (h.key === head.key ? { ...h, ledger: id } : h)))}
              label={index === 0 ? 'Ledger' : `Ledger ${index + 1}`}
              suggestedGroup={suggestedHeadGroup(kind)}
            />
            {head.description && <p className="mt-1 text-xs text-muted-foreground">{head.description}</p>}
            {errors[`head-${head.key}-ledger`] && <p role="alert" className="mt-1 text-sm text-destructive">{errors[`head-${head.key}-ledger`]}</p>}
          </div>
          <Field label="Amount (₹)" error={errors[`head-${head.key}-amount`]}>
            {(props) => (
              <Input {...props} inputMode="decimal" className="text-right tabular-nums" value={head.amount} onChange={(e) => setHeads(heads.map((h) => (h.key === head.key ? { ...h, amount: e.target.value } : h)))} />
            )}
          </Field>
          {heads.length > 1 && (
            <Button type="button" variant="ghost" size="icon" aria-label={`Remove ledger ${index + 1}`} className="mt-6" onClick={() => setHeads(heads.filter((h) => h.key !== head.key))}>
              <X />
            </Button>
          )}
        </div>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => setHeads([...heads, blankHead()])}>
          <Plus /> Add another ledger
        </Button>
        {items.length > 1 && allPriced && itemsTie && heads.length === 1 && (
          <Button type="button" size="sm" variant="outline" loading={itemLedgers.isPending} onClick={() => void splitByLines()}>
            Use one ledger per item
          </Button>
        )}
      </div>
    </fieldset>
  )

  const books = (
    <div className="grid gap-4">
      {kindClasses.length > 0 && (
        <Field label="Voucher class" hint="Fills in the ledger and the GST rate; you can still change them">
          {(props) => (
            <Select {...props} defaultValue="" onChange={(e) => chooseClass(e.target.value)}>
              <option value="">No class</option>
              {kindClasses.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </Select>
          )}
        </Field>
      )}
      {items.length > 0 && headRows}
      {canItemwise && <Checkbox label="Post each item to its own ledger and keep it as a stock item" checked={itemwise} onChange={(e) => setItemwiseOff(!e.target.checked)} />}
      {purchase && <Checkbox label="Reverse charge: the GST is ours to pay, not the supplier’s" checked={rcm} onChange={(e) => setRcm(e.target.checked)} />}
      <div className="grid items-start gap-4 @2xl:grid-cols-2">
        {canSeeGst ? (
          <div className="grid gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="own-gstin" className="text-sm font-medium">Client’s GSTIN on this bill</label>
              <Button type="button" variant="ghost" size="sm" className="h-7 gap-1 px-2 text-xs" onClick={() => setAddingGstin(true)} aria-label="Add a GSTIN for this client">
                <Plus className="size-3.5" aria-hidden /> Add GSTIN
              </Button>
            </div>
            <Select id="own-gstin" value={ownGstin} aria-invalid={!!errors.own_gstin} onChange={(e) => setOwnGstin(e.target.value)}>
              <option value="">{ownGstins.length > 1 ? 'Choose the GSTIN the invoice is made out to' : ownGstins.length === 1 ? 'Not stated' : 'No GSTIN on record yet'}</option>
              {ownGstins.map((r) => (
                <option key={r.id} value={r.gstin}>{r.gstin} · state {r.state_code}</option>
              ))}
              {/* What the invoice printed, when the client has no such GSTIN yet: kept so it is not lost, and "Add GSTIN" opens with it. */}
              {ownGstin.trim() && !ownOnRecord && <option value={ownGstin}>{ownGstin.trim().toUpperCase()} · from the invoice, not on record</option>}
            </Select>
            {ownGstin.trim() && !ownOnRecord && <p className="text-xs text-muted-foreground">This GSTIN is not one of the client’s yet. Add it so every file is told apart exactly.</p>}
            {errors.own_gstin && <p role="alert" className="text-xs text-destructive">{errors.own_gstin}</p>}
          </div>
        ) : (
          <Field label="Client’s GSTIN on this bill" hint="Only needed if the client has more than one" error={errors.own_gstin} mask="gstin">
            {(props, m) => <Input {...props} {...m} value={ownGstin} onChange={(e) => setOwnGstin(e.target.value)} />}
          </Field>
        )}
        <Field label="Narration">{(props) => <Input {...props} value={narration} onChange={(e) => setNarration(e.target.value)} />}</Field>
      </div>
    </div>
  )

  return (
    <form
      id={formId}
      aria-busy={saving || undefined}
      className="@container grid gap-5 [&>*]:min-w-0"
      noValidate
      onKeyDown={(e) => advanceOnEnter(e, e.currentTarget)}
      onSubmit={(e) => {
        e.preventDefault()
        if (!saving) void submit()
      }}
    >
      <div className="grid gap-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <div>
            <Select aria-label="Voucher type" aria-invalid={!!errors.kind || undefined} className="h-10 w-auto min-w-44 text-base font-semibold" value={kindChosen ? kind : ''} onChange={(e) => changeKind(e.target.value as VoucherKind)}>
              {!kindChosen && <option value="" disabled>Purchase or sale?</option>}
              {VOUCHER_KINDS.map((k) => (
                <option key={k.value} value={k.value}>{k.label}</option>
              ))}
            </Select>
            {errors.kind && <p role="alert" className="mt-1 text-sm text-destructive">{errors.kind}</p>}
          </div>
          {printed != null && (
            <p role="status" aria-label="Check against the bill" className={off ? 'flex items-center gap-1.5 text-sm text-warning' : 'flex items-center gap-1.5 text-sm text-success'}>
              {off ? <TriangleAlert className="size-4" aria-hidden /> : <Check className="size-4" aria-hidden />}
              {off ? `${formatPaise(Math.abs(off))} ${off > 0 ? 'more' : 'less'} than the bill’s total of ${formatPaise(printed)}` : 'Adds up to the total on the bill'}
            </p>
          )}
        </div>

        {(notes.length > 0 || unbookedCharges > 0) && (
          <ul aria-label="To check" className="grid gap-1 rounded-md border border-accent-edge bg-accent px-3 py-2 text-sm text-warning">
            {notes.map((note) => <li key={note}>{note}</li>)}
            {unbookedCharges > 0 && (
              <li className="flex flex-wrap items-center gap-2">
                <span>The bill charges {formatPaise(unbookedCharges)} of freight or other charges. On this kind of bill they are part of the value before GST.</span>
                <Button type="button" size="sm" variant="outline" className="h-7" onClick={chargesIntoValue}>Add to the value</Button>
              </li>
            )}
          </ul>
        )}

        <div className="grid grid-cols-1 items-start gap-4 @md:grid-cols-2 @3xl:grid-cols-[minmax(0,2fr)_minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.2fr)]">
          <div data-bill-part="party">
          <Field label={partyLabel} error={errors.party}>
            {(props) => (
              <Select
                {...props}
                value={newParty ? NEW_PARTY : partyId}
                onChange={(e) => {
                  setMatchedNote('')
                  const chosen = e.target.value
                  setNewParty(chosen === NEW_PARTY ? { name: normaliseName(counterFacts?.name ?? ''), gstin: counterFacts?.gstin ?? '' } : null)
                  setPartyId(chosen === NEW_PARTY ? '' : chosen)
                  setNameChecked(false)
                }}
              >
                <option value="">Choose…</option>
                {suitable.map((p) => (
                  <option key={p.id} value={p.id}>{normaliseName(p.canonical_name)}</option>
                ))}
                {partyId && otherSide?.id === partyId && <option value={partyId}>{normaliseName(otherSide.canonical_name)} (on the other side)</option>}
                <option value={NEW_PARTY}>+ Add a new {partyLabel.toLowerCase()}…</option>
              </Select>
            )}
          </Field>
          </div>
          <div data-bill-part="number">
          <Field label="Bill no." error={errors.reference}>
            {(props) => <Input {...props} autoComplete="off" title="The same number from the same party is refused as a duplicate." value={reference} onChange={(e) => setReference(e.target.value)} />}
          </Field>
          </div>
          <div data-bill-part="date">
            <Field label="Date" error={errors.bill_date}>{(props) => <DateInput {...props} value={billDate} onChange={(e) => setBillDate(e.target.value)} />}</Field>
          </div>
          {!prefill?.reviseBill && (kind === 'PURCHASE' || kind === 'SALES') && (
            <Field label={kind === 'SALES' ? 'Received into' : 'Paid from'}>
              {(props) => (
                <Select {...props} title="For a cash bill: it is booked as settled, with its payment. Leave it to settle later from the bank statement." value={paidFrom} onChange={(e) => setPaidFrom(e.target.value)}>
                  <option value="">Not paid yet</option>
                  {(ledgers.data ?? []).filter((l) => l.group === 'CASH' || l.group === 'BANK').map((l) => (
                    <option key={l.id} value={l.id}>{l.name}</option>
                  ))}
                </Select>
              )}
            </Field>
          )}
        </div>

        {counterFacts?.name && !prefill?.reviseBill && (
          <PartyPanel
            label={partyLabel}
            read={counterFacts}
            party={partyRecord ? { name: partyRecord.canonical_name, gstin: partyRecord.gstin ?? '' } : undefined}
            how={partyRecord && partyRecord.id === facts?.matched?.id ? facts?.matched?.how : undefined}
            isNew={!!newParty}
          />
        )}
        {matchedNote && <p className="text-xs text-success">{matchedNote}</p>}
        {otherSide && (
          <p role="status" className="flex flex-wrap items-center gap-2 text-xs text-warning">
            {normaliseName(otherSide.canonical_name)} is on file as a {purchaseSide ? 'customer' : 'supplier'}.
            <Button type="button" size="sm" variant="outline" className="h-7" disabled={makingBoth} onClick={() => void makeBoth(otherSide)}>
              Make them a {purchaseSide ? 'supplier' : 'customer'} too
            </Button>
          </p>
        )}
        {similar && !(picked?.id === facts?.matched?.id) && (
          <p className="text-xs text-warning">
            Matched to {normaliseName(similar.party)} by a similar name; the page was read as {similar.read}. Change it if this is someone else.
          </p>
        )}
        {newParty && (
          <div role="group" aria-label={`New ${partyLabel.toLowerCase()}`} className="grid items-start gap-3 rounded-md border border-dashed p-3 @xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
            <Field label="Name" error={errors.newPartyName}>{(props) => <Input {...props} value={newParty.name} onChange={(e) => { setNewParty({ ...newParty, name: e.target.value }); setNameChecked(false) }} />}</Field>
            <Field label="GSTIN (blank if unregistered)" error={errors.newPartyGstin} mask="gstin">
              {(props, m) => <Input {...props} {...m} value={newParty.gstin} onChange={(e) => setNewParty({ ...newParty, gstin: e.target.value })} />}
            </Field>
            {!otherSide && (
              <div className="grid max-w-48 gap-1 @xl:mt-5">
                <Button type="button" variant="outline" loading={addingParty} disabled={saving} onClick={() => void saveParty()}>Save {partyLabel.toLowerCase()}</Button>
                <p className="text-xs text-muted-foreground">Not on file yet. Saving the bill adds them too.</p>
              </div>
            )}
            {nameByHand && (
              <NameCheck
                documentId={prefill?.document}
                name={newParty.name}
                checked={nameChecked}
                error={nameChecked ? undefined : errors.nameCheck}
                onCheck={confirmName}
              />
            )}
          </div>
        )}
      </div>

      {items.length > 0 ? (
        <div data-bill-part="items">
          <ItemsGrid
            items={items}
            products={products.data ?? []}
            onEdit={(index, patch) => changeLines(items.map((line, i) => (i === index ? editedLine(line, patch, interState) : line)), Object.keys(patch).join() === 'gst_rate')}
            onChange={(next) => changeLines(next)}
          />
          {!itemsTie && (
            <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-warning">
              {allPriced ? `The lines add up to ${formatPaise(itemsSum)}, and ${formatPaise(headsTotal)} is being booked before GST.` : `Some lines have no amount. ${formatPaise(headsTotal)} is being booked before GST.`}
              {allPriced && heads.length === 1 && (
                <Button type="button" size="sm" variant="outline" onClick={() => setHeads(heads.map((h) => ({ ...h, amount: asRupees(itemsSum) })))}>Use the lines’ total</Button>
              )}
            </p>
          )}
        </div>
      ) : (
        <section aria-label="What it is for" className="grid gap-3">
          <h3 className="text-sm font-semibold text-heading">What it is for</h3>
          {headRows}
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" size="sm" variant="ghost" className="-ml-2 text-link" onClick={() => setItems([blankLine()])}>
              <Plus /> Add items instead
            </Button>
            {onReadAgain && (
              <>
                <span className="text-sm text-muted-foreground">No lines were read from this invoice.</span>
                <Button type="button" size="sm" variant="outline" loading={readingAgain} onClick={onReadAgain}>Read the lines again</Button>
              </>
            )}
          </div>
        </section>
      )}

      <div className="grid items-start gap-6 @4xl:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="@container min-w-0">
          <BillDetailsPanel purchaseSide={purchaseSide} details={details} onChange={setDetails} errors={errors} books={books} goTo={goTo} />
        </div>
        <div data-bill-part="totals">
        <BillTotals
          kind={kind}
          taxable={headsTotal}
          taxes={tax}
          onTax={(key, value) => {
            setTaxTouched(true)
            setTax({ ...tax, [key]: value })
          }}
          charges={charges}
          onCharge={(key, value) => {
            if (key === 'tds') setTdsRate(null)
            setCharges({ ...charges, [key]: value })
            if (key !== 'discount' && key !== 'tds' && roundBy === 'bill') setRoundBy('sum')
          }}
          tdsSection={tdsSection}
          onTdsSection={(value) => {
            setTdsSection(value)
            setTdsRate(null)
            if (tdsRate != null || !value) setCharges({ ...typedCharges, tds: '' })
          }}
          tdsRate={tdsRate}
          onTdsRate={setTdsRate}
          rcm={rcm}
          roundOff={roundOff}
          onRoundOff={(value) => {
            setRoundBy('person')
            setRoundText(value)
          }}
          onRoundToRupee={() => setRoundBy('sum')}
          canRound={!unreadable && headsTotal > 0}
          total={billTotal}
          party={preview.party}
          partyLabel={partyLabel}
          error={typedHeads.length > 0 ? preview.error : null}
        />
        </div>
      </div>

      {errors.root && <p role="alert" className="text-sm text-destructive">{errors.root}</p>}

      {addingGstin && (
        <AddGstinDialog
          clientId={clientId}
          initialGstin={ownGstin.trim() && !ownOnRecord ? ownGstin.trim().toUpperCase() : ''}
          onAdded={(gstin) => setOwnGstin(gstin)}
          onClose={() => setAddingGstin(false)}
        />
      )}
    </form>
  )
}
