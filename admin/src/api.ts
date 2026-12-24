// The one place that talks to the admin's server. The session is a cookie; a change carries Django's CSRF token.

import { forget, working } from './feedback'

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message)
  }
}

let csrf: string | null = null

async function csrfToken(): Promise<string> {
  if (!csrf) csrf = ((await (await fetch('/auth/csrf/')).json()) as { csrfToken: string }).csrfToken
  return csrf
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const done = working(path, method === 'POST')
  try {
    return await ask<T>(method, path, body)
  } finally {
    done()
  }
}

async function ask<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const form = body instanceof FormData
  if (method === 'POST') {
    if (!form) headers['Content-Type'] = 'application/json'
    headers['X-CSRFToken'] = await csrfToken()
  }
  const response = await fetch(path, { method, headers, body: form ? body : body === undefined ? undefined : JSON.stringify(body) })
  const data = (await response.json().catch(() => ({}))) as { code?: string; detail?: string }
  // Signing in or out rotates the token.
  if (path.startsWith('/auth/')) csrf = null
  if (response.status === 401 && path.startsWith('/admin-api/')) {
    forget()
    dispatchEvent(new Event('signed-out'))
  }
  // Whatever was changed may show on any screen, and the next person to sign in must not see this one's.
  if (method === 'POST') forget()
  if (!response.ok) throw new ApiError(response.status, data.code ?? 'error', data.detail ?? `The server answered ${response.status}.`)
  return data as T
}

/** A file made on the spot: fetched like any change, then handed to the browser to save. */
export async function download(path: string, body: unknown): Promise<void> {
  const done = working(path, true)
  try {
    await fetchFile(path, body)
  } finally {
    done()
  }
}

async function fetchFile(path: string, body: unknown): Promise<void> {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': await csrfToken() }, body: JSON.stringify(body) })
  if (!response.ok) {
    const said = (await response.json().catch(() => ({}))) as { code?: string; detail?: string }
    throw new ApiError(response.status, said.code ?? 'error', said.detail ?? `The server answered ${response.status}.`)
  }
  const url = URL.createObjectURL(await response.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ?? 'export.zip'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export const get = <T>(path: string) => request<T>('GET', path)
export const post = <T = Record<string, never>>(path: string, body: unknown = {}) => request<T>('POST', path, body)

export interface Firm {
  id: string
  name: string
  is_active: boolean
  people: number
  pending_invites: number
  clients: number
  last_activity: string | null
  created_at: string
  read_only?: boolean
  failed_jobs?: number
  trial_ends_on?: string | null
  suspended_message?: string
}
export interface Person {
  membership_id: string
  user_id: string
  firm_id: string
  firm_name: string
  email: string
  full_name: string
  role: string
  is_active: boolean
  is_owner: boolean
  two_step: boolean
}
export interface Limits {
  max_members: number | null
  max_clients: number | null
  trial_ends_on: string | null
}
export interface ClientRow {
  id: string
  name: string
  lead: string | null
  team_size: number
  bank_accounts: number
  statements: number
  created_at: string
}
export interface Job {
  id: string
  firm_name: string
  kind: string
  status: string
  progress: number
  error_code: string
  created_at: string
  finished_at: string | null
}
export interface Invite {
  id: string
  email: string
  role: string
  owner: boolean
  state: string
  expires_at: string
}
export interface Log {
  actions: { at: string; who: string; action: string; target: string; firm_id: string | null; reason: string; before: Record<string, unknown>; after: Record<string, unknown> }[]
  shown: number
  requests: { at: string; who: string | null; firm_name: string | null; method: string; path: string; what: string; status: number }[]
}

export const ROLES = [
  ['FIRM_ADMIN', 'Firm administrator'],
  ['SENIOR_CA', 'Senior CA'],
  ['STAFF', 'Staff'],
  ['READ_ONLY', 'Read only'],
] as const

export interface Plan {
  id: string
  name: string
  version: number
  per_client_paise: number
  minimum_paise: number
  included_clients: number
  at: string
}
export interface InvoiceRow {
  id: string
  kind: 'invoice' | 'credit'
  number: string
  firm_id: string
  firm_name: string
  month: string | null
  issued_on: string
  due_on: string | null
  taxable_paise: number
  tax_paise: number
  total_paise: number
  credited_paise: number
  paid_paise: number
  tds_paise: number
  left_paise: number
  against: string | null
  state: 'credit' | 'credited' | 'refund_due' | 'paid' | 'overdue' | 'due'
}
export interface PaymentRow {
  id: string
  invoice: string
  firm_id: string
  firm_name: string
  received_on: string
  amount_paise: number
  tds_paise: number
  mode: string
  reference: string
  reversal: boolean
  reversed: boolean
}
export interface Subscription {
  plan: Plan
  discount_percent: number
  discount_until: string | null
  legal_name: string
  gstin: string
  state_code: string
  address: string
  email: string
}
export interface Business {
  legal_name: string
  address: string
  gstin: string
  sac: string
  email: string
  due_days: number
  usd_rate: string
}
