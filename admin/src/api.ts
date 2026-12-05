// The one place that talks to the admin's server. The session is a cookie; a change carries Django's CSRF token.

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
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method === 'POST') {
    headers['Content-Type'] = 'application/json'
    headers['X-CSRFToken'] = await csrfToken()
  }
  const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  const data = (await response.json().catch(() => ({}))) as { code?: string; detail?: string }
  // Signing in or out rotates the token.
  if (path.startsWith('/auth/')) csrf = null
  if (!response.ok) throw new ApiError(response.status, data.code ?? 'error', data.detail ?? `The server answered ${response.status}.`)
  return data as T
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
  actions: { at: string; who: string; action: string; target: string; firm_id: string | null; reason: string }[]
  requests: { at: string; who: string | null; firm_name: string | null; method: string; path: string; status: number }[]
}

export const ROLES = [
  ['FIRM_ADMIN', 'Firm administrator'],
  ['SENIOR_CA', 'Senior CA'],
  ['STAFF', 'Staff'],
  ['READ_ONLY', 'Read only'],
] as const
