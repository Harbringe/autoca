// What goes to the government beside the GSTR-1 itself: the kind of supply each sale is, tax on advances, the GSTR-3B and GSTR-9, the
// logins at NIC, and one bill's e-invoice and e-way bill.

import { keepPreviousData, queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import type { Choice, Gstr1Row } from './books'
import { clientKeys, useInvalidateClient, V1 } from './clients'

const registrationUrl = (clientId: string, registration: string) => `${V1}/clients/${clientId}/gst/registrations/${registration}/`

// -- kinds of supply

export type SupplyShow = 'untold' | 'special' | 'all'
export type SupplyRow = Gstr1Row & { told: boolean; buyer_rate: string | number | null }
export interface SupplyRows {
  rows: SupplyRow[]
  total: number
  untold: number
  supply_types: Choice[]
  ecommerce_roles: Choice[]
}
export interface SupplySaid {
  supply_type?: string
  is_debit_note?: boolean
  buyer_rate?: string | null
  shipping_bill_no?: string
  shipping_bill_date?: string | null
  port_code?: string
  ecommerce?: string
  ecommerce_gstin?: string
}

const supplyUrl = (clientId: string) => `${V1}/clients/${clientId}/reports/gstr1/supply-types/`

export const supplyTypes = (clientId: string, month: string, registration: string, show: SupplyShow, q: string) =>
  queryOptions({
    queryKey: clientKeys.part(clientId, 'reports', 'supply-types', month, registration, show, q),
    queryFn: () => raw.get<SupplyRows>(supplyUrl(clientId), { month, show, ...(q ? { q } : {}), ...(registration ? { registration } : {}) }),
    placeholderData: keepPreviousData,
  })

export function useSaySupplyType(clientId: string) {
  const invalidate = useInvalidateClient(clientId)
  return useMutation({
    mutationFn: (body: SupplySaid & { bills: string[] }) => raw.put<undefined>(supplyUrl(clientId), body),
    onSuccess: invalidate,
  })
}

// -- tax on advances

export interface Advance {
  id: string
  month: string
  kind: 'RECEIVED' | 'ADJUSTED'
  place_of_supply: string
  rate: string
  amount_paise: number
  tax_paise: number
  corrects: string | null
  note: string
}
export interface Advances {
  covers: string[]
  rows: Advance[]
  unapplied: { party: string; date: string; amount_paise: number }[]
}

export const gstAdvances = (clientId: string, registration: string, month: string) =>
  queryOptions({
    queryKey: clientKeys.part(clientId, 'reports', 'gst-advances', registration, month),
    queryFn: () => raw.get<Advances>(`${registrationUrl(clientId, registration)}advances/`, { month }),
  })

export function useAdvanceActions(clientId: string, registration: string) {
  const onSuccess = useInvalidateClient(clientId)
  const at = `${registrationUrl(clientId, registration)}advances/`
  return {
    add: useMutation({ mutationFn: (body: Partial<Omit<Advance, 'id' | 'tax_paise'>>) => raw.post<Advances>(at, body), onSuccess }),
    remove: useMutation({ mutationFn: (id: string) => raw.delete<Advances>(`${at}${id}/`), onSuccess }),
  }
}

// -- the GSTR-3B and the GSTR-9

export type ReturnForm = 'gstr3b' | 'gstr9'
export type Figures = Record<string, Record<string, number>>
export interface SheetRow {
  key: string
  table: string
  label: string
  values: Record<string, number>
  editable: string[]
}
export interface Use {
  head: string
  paise: number
  kind?: string
  reverse_charge?: boolean
  from?: string
}
export interface Payment {
  approve?: string
  due?: Use[]
  credit?: Use[]
  cash?: Use[]
  /** Below nothing this period: kept by the portal for the same tax later. */
  carried?: Use[]
  from_earlier?: Use[]
  credit_available?: Use[]
  short?: { head: string; kind: string; short_paise: number }[]
  rule_86b?: boolean
  rule_86b_may_apply?: boolean
}
export interface PeriodTax {
  month: string
  igst: number
  cgst: number
  sgst: number
  cess: number
}
export interface Breakup {
  confirmed_at: string | null
  from_portal: boolean
  rows: PeriodTax[]
}
export interface PortalReturnState {
  form: string
  period: string
  enabled: boolean
  status: '' | 'SAVED' | 'PAID' | 'PROCEEDED' | 'FILED'
  is_nil: boolean
  nil_possible: boolean
  rows: SheetRow[]
  typed: Figures
  problems: string[]
  remarks: string[]
  books_changed: boolean
  fetched_at: string | null
  saved_at: string | null
  paid_at: string | null
  payment: Payment | null
  filed_at: string | null
  ack_num: string
  portal_state?: 'processed' | 'pending' | 'errors'
  errors?: string[]
  differences?: string[]
  warnings?: string[]
  to_pay?: Payment | null
  nothing_to_pay?: boolean
  breakup_needed?: boolean
  breakup?: Breakup | null
}
export type ReturnStep = 'fetch' | 'save' | 'nil' | 'check' | 'proceed' | 'pay' | 'breakup' | 'evc' | 'file'

const returnUrl = (clientId: string, registration: string, form: ReturnForm, period: string) => `${registrationUrl(clientId, registration)}returns/${form}/${period}/`
const returnKey = (clientId: string, registration: string, form: ReturnForm, period: string) => clientKeys.part(clientId, 'reports', 'portal-return', form, registration, period)

export const portalReturn = (clientId: string, registration: string, form: ReturnForm, period: string) =>
  queryOptions({
    queryKey: returnKey(clientId, registration, form, period),
    queryFn: () => raw.get<PortalReturnState>(returnUrl(clientId, registration, form, period)),
    retry: false,
  })

export function useReturnStep(clientId: string, registration: string, form: ReturnForm, period: string) {
  const invalidate = useInvalidateClient(clientId)
  const at = returnUrl(clientId, registration, form, period)
  return useMutation({
    mutationFn: ({ name, body }: { name: ReturnStep | 'figures'; body: object }) =>
      name === 'figures' ? raw.put<PortalReturnState | undefined>(at, body) : raw.post<PortalReturnState | undefined>(`${at}${name}/`, body),
    onSuccess: invalidate,
  })
}

// -- a quarterly filer's tax for the first two months, and the GSTR-9C: made ready here, finished on the portal

export type HeadAmounts = Omit<PeriodTax, 'month'>
export interface MonthlyWay {
  available: boolean
  why: string
  amounts: HeadAmounts | null
  still: HeadAmounts | null
}
export type MonthlyMethod = 'fixed' | 'self_assessed'
export interface MonthlyTaxState {
  month: string
  applies: boolean
  why: string
  due_on: string
  fetched_at: string | null
  method: '' | MonthlyMethod
  remarks: string[]
  nothing_needed: boolean
  cash_balance: HeadAmounts | null
  fixed: MonthlyWay | null
  self_assessed: MonthlyWay | null
  deposits: (HeadAmounts & { date: string; reference: string })[]
}

const monthlyUrl = (clientId: string, registration: string, month: string) => `${registrationUrl(clientId, registration)}monthly-tax/${month}/`

export const monthlyTax = (clientId: string, registration: string, month: string) =>
  queryOptions({
    queryKey: clientKeys.part(clientId, 'reports', 'monthly-tax', registration, month),
    queryFn: () => raw.get<MonthlyTaxState>(monthlyUrl(clientId, registration, month)),
    retry: false,
  })

export function useMonthlyTaxActions(clientId: string, registration: string, month: string) {
  const onSuccess = useInvalidateClient(clientId)
  const at = monthlyUrl(clientId, registration, month)
  return {
    fetch: useMutation({ mutationFn: () => raw.post<MonthlyTaxState>(`${at}fetch/`), onSuccess }),
    choose: useMutation({ mutationFn: (method: MonthlyMethod) => raw.post<MonthlyTaxState>(at, { method }), onSuccess }),
  }
}

export interface NineCState {
  period: string
  rows: SheetRow[]
  typed: Figures
  reasons: Record<string, string[]>
  problems: string[]
  remarks: string[]
  gstr9_filed: boolean
  filed_at: string | null
  ack_num: string
}

const nineCUrl = (clientId: string, registration: string, period: string) => `${registrationUrl(clientId, registration)}gstr9c/${period}/`

export const nineC = (clientId: string, registration: string, period: string) =>
  queryOptions({
    queryKey: clientKeys.part(clientId, 'reports', 'gstr9c', registration, period),
    queryFn: () => raw.get<NineCState>(nineCUrl(clientId, registration, period)),
    retry: false,
  })

export const nineCExport = (clientId: string, registration: string, period: string) => raw.blob(`${nineCUrl(clientId, registration, period)}export/`)

export function useNineCActions(clientId: string, registration: string, period: string) {
  const onSuccess = useInvalidateClient(clientId)
  const at = nineCUrl(clientId, registration, period)
  return {
    keep: useMutation({ mutationFn: (body: { rows: Figures; reasons: Record<string, string[]> }) => raw.put<NineCState>(at, body), onSuccess }),
    filed: useMutation({ mutationFn: (body: { ack_num: string; filed_on: string }) => raw.post<NineCState>(`${at}filed/`, body), onSuccess }),
  }
}

// -- consolidated e-way bills

export interface TripSheets {
  can_go: { ewb_no: string; reference: string; party: string; total_paise: number; valid_until: string | null }[]
  made: { id: string; number: string; made_at: string; eways: string[]; vehicle_no: string; place: string; replaced_by: string }[]
}
export interface TripFound {
  number: string
  status: 'active' | 'cancelled'
  vehicle_no: string
  place: string
  bills: { ewb_no: string; reference: string; from_name: string; to_name: string; total_paise: number; valid_until: string | null; active: boolean }[]
}

const tripUrl = (clientId: string, registration: string) => `${registrationUrl(clientId, registration)}consolidated-eways/`
const tripKey = (clientId: string, registration: string) => clientKeys.part(clientId, 'gst', 'consolidated-eways', registration)

export const tripSheets = (clientId: string, registration: string) =>
  queryOptions({ queryKey: tripKey(clientId, registration), queryFn: () => raw.get<TripSheets>(tripUrl(clientId, registration)) })

export function useTripActions(clientId: string, registration: string) {
  const queryClient = useQueryClient()
  const at = tripUrl(clientId, registration)
  const onSuccess = (got: TripSheets) => queryClient.setQueryData(tripKey(clientId, registration), got)
  return {
    make: useMutation({ mutationFn: (body: object) => raw.post<TripSheets>(at, body), onSuccess }),
    move: useMutation({ mutationFn: ({ id, body }: { id: string; body: object }) => raw.post<TripSheets>(`${at}${id}/vehicle/`, body), onSuccess }),
    lookUp: useMutation({ mutationFn: (number: string) => raw.post<TripFound>(`${at}look-up/`, { number }) }),
  }
}

// -- NIC

export type NicService = 'EINVOICE' | 'EWAYBILL'
export interface NicState {
  enabled: boolean
  logins: Record<NicService, boolean>
}
export interface EInvoicingApplies {
  applies: boolean
  years_over: string[]
  unknown: string[]
}
export interface FoundEInvoice {
  irn: string
  status: 'active' | 'cancelled'
  ack_no: string
  sold: boolean
  kind: string
  number: string
  date: string
  party: string
  gstin: string
  taxable_paise: number
  igst_paise: number
  cgst_paise: number
  sgst_paise: number
  cess_paise: number
  total_paise: number
  bill: string | null
  agrees: boolean
}

const nicKey = (clientId: string, registration: string) => clientKeys.part(clientId, 'gst', 'nic', registration)

export const nicLogins = (clientId: string, registration: string) =>
  queryOptions({
    queryKey: nicKey(clientId, registration),
    queryFn: () => raw.get<NicState>(`${registrationUrl(clientId, registration)}nic-logins/`),
  })

export function useNicActions(clientId: string, registration: string) {
  const queryClient = useQueryClient()
  const at = registrationUrl(clientId, registration)
  const onSuccess = (got: NicState) => queryClient.setQueryData(nicKey(clientId, registration), got)
  return {
    save: useMutation({ mutationFn: (body: { service: NicService; username: string; password: string }) => raw.post<NicState>(`${at}nic-logins/`, body), onSuccess }),
    remove: useMutation({ mutationFn: (service: NicService) => raw.delete<NicState>(`${at}nic-logins/?service=${service}`), onSuccess }),
    applies: useMutation({ mutationFn: () => raw.post<EInvoicingApplies>(`${at}e-invoicing-applies/`) }),
    lookUp: useMutation({ mutationFn: (irn: string) => raw.post<FoundEInvoice>(`${at}e-invoice/`, { irn }) }),
  }
}

export interface BillEDocument {
  enabled: boolean
  /** Whether it can be registered as an e-invoice, and whether an e-way bill can be made for it. */
  can_issue: boolean
  can_travel: boolean
  going: 'to_customer' | 'from_customer' | 'to_supplier'
  registration: string | null
  logins: Record<NicService, boolean>
  irn: string
  irn_ack_no: string
  irn_at: string | null
  irn_cancelled_at: string | null
  irn_cancellable: boolean
  ewb_no: string
  ewb_at: string | null
  ewb_valid_until: string | null
  ewb_cancelled_at: string | null
  ewb_cancellable: boolean
  details: Record<string, string | number | null>
}

const eDocumentKey = (clientId: string, billId: string) => clientKeys.part(clientId, 'bills', 'e-document', billId)

export const billEDocument = (clientId: string, billId: string) =>
  queryOptions({
    queryKey: eDocumentKey(clientId, billId),
    queryFn: () => raw.get<BillEDocument>(`${V1}/clients/${clientId}/bills/${billId}/e-document/`),
    retry: false,
  })

export function useEDocumentActions(clientId: string, billId: string) {
  const queryClient = useQueryClient()
  const at = `${V1}/clients/${clientId}/bills/${billId}/e-document/`
  return {
    act: useMutation({
      mutationFn: ({ step, body }: { step: string; body: object }) => raw.post<BillEDocument>(`${at}${step}/`, body),
      onSuccess: (got) => queryClient.setQueryData(eDocumentKey(clientId, billId), got),
    }),
    pdf: useMutation({ mutationFn: (which: 'einvoice' | 'eway') => raw.post<{ url: string }>(`${at}pdf/`, { which }) }),
  }
}
