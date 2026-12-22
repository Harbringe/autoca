import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { get, post } from './api'
import { App } from './App'

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), get: vi.fn(), post: vi.fn() }))

const FIRM = { id: 'f1', name: 'Sample Firm', is_active: true, people: 2, pending_invites: 0, clients: 3, last_activity: null, created_at: '2026-10-01T00:00:00Z' }
const OWNER = { membership_id: 'm1', user_id: 'u1', firm_id: 'f1', firm_name: 'Sample Firm', email: 'owner@example.test', full_name: '', role: 'FIRM_ADMIN', is_active: true, is_owner: true, two_step: true }
const STAFF = { ...OWNER, membership_id: 'm2', user_id: 'u2', email: 'staff@example.test', role: 'STAFF', is_owner: false, two_step: false }

const ZERO = { requests: 0, errors: 0, cpu_ms: 0, db_ms: 0, db_queries: 0, bytes_in: 0, bytes_out: 0, jobs: 0, jobs_failed: 0, job_ms: 0, job_cpu_ms: 0, uploads: 0, edits: 0, deletes: 0, ai_calls: 0, ai_failed: 0, ai_tokens: 0, ai_cost_micro_usd: 0, storage_bytes: 0 }
const USAGE = { ...ZERO, firm_id: 'f1', name: 'Sample Firm', billable_clients: 2, ai_cost_micro_usd: 1_500_000, requests: 1234 }

const NONE = { gross_paise: 0, credit_paise: 0, net_paise: 0, by: {}, gross_cents: 0, credit_cents: 0, net_cents: 0, by_cents: {} }

function serve(path: string) {
  if (path === '/admin-api/me') return Promise.resolve({ email: 'op@example.test', id: 'me', role: 'owner' })
  if (path === '/admin-api/firms') return Promise.resolve({ firms: [FIRM] })
  if (path.startsWith('/admin-api/usage')) return Promise.resolve({ month: '2026-12', since: '2026-12-01', firms: [USAGE], days: [] })
  if (path === '/admin-api/costs/credits') return Promise.resolve({ left: null, used: { cents: 0, paise: 0 }, daily: null, pace_month: '2026-11', until: null })
  if (path.startsWith('/admin-api/costs')) return Promise.resolve({ month: '2026-12', total: NONE, unsplit: NONE, invoiced_paise: 0, firms: [], lines: [], trend: [], categories: [] })
  if (path === '/admin-api/income') return Promise.resolve({ recurring_paise: 250_000, from_month: '2026-11', paying: 1, trials: 0, no_plan: 0, trials_ended: 0, trials_kept: 0, lost: 0 })
  if (path === '/admin-api/alerts') return Promise.resolve({ alerts: [] })
  if (path === '/admin-api/health') return Promise.resolve({ firms: { f1: { state: 'watch', reasons: ['Has never been used'], steps: [{ name: 'Added a client', done: true }], changes: 0, changes_before: null } } })
  if (path === '/admin-api/jobs') return Promise.resolve({ jobs: [] })
  if (path.startsWith('/admin-api/firms/f1/usage')) return Promise.resolve({ clients: [{ ...ZERO, client_id: 'c1', name: 'Sample Client', billable: true, uploads: 3, storage_bytes: 5 * 1024 * 1024 }] })
  if (path === '/admin-api/firms/f1/billing') return Promise.resolve({ subscription: null, plans: [], invoices: [], payments: [] })
  if (path === '/admin-api/firms/f1') return Promise.resolve({ firm: FIRM, people: [OWNER, STAFF], invites: [], clients: [], limits: { max_members: 5, max_clients: null, trial_ends_on: null }, access: { state: 'active', message: '', until: null }, note: '' })
  return Promise.resolve({ actions: [{ at: '2026-12-01T10:00:00Z', who: 'op@example.test', action: 'firm.limits', target: 'Sample Firm', firm_id: 'f1', reason: 'upgrade', before: { max_members: 5 }, after: { max_members: 9 } }], requests: [], shown: 500 })
}

async function openFirm(tab?: string) {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Firms' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Sample Firm' }))
  await screen.findByRole('heading', { name: /Sample Firm/ })
  if (tab) fireEvent.click(screen.getByRole('tab', { name: tab }))
}
const why = (reason: string) => fireEvent.change(screen.getByLabelText('Reason, kept permanently'), { target: { value: reason } })
const manage = async (email: string, step: string) => {
  fireEvent.click(await screen.findByRole('button', { name: `Manage ${email}` }))
  fireEvent.click(screen.getByRole('button', { name: step }))
}

describe('admin app', () => {
  beforeEach(() => {
    location.hash = ''
    vi.mocked(get).mockReset().mockImplementation(serve as never)
    vi.mocked(post).mockReset().mockResolvedValue({ link: 'https://app.example.test/reset/abc' } as never)
  })

  it('disables a firm only once a reason is given, with the message their people will see', async () => {
    await openFirm()
    fireEvent.click(screen.getByRole('button', { name: 'Disable firm' }))
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled()
    why('unpaid')
    fireEvent.change(screen.getByLabelText('Message the firm will see'), { target: { value: 'Please contact us' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/disable', { reason: 'unpaid', message: 'Please contact us' }))
  })

  it('offers no way to remove or disable a firm owner', async () => {
    await openFirm('People')
    fireEvent.click(await screen.findByRole('button', { name: 'Manage owner@example.test' }))
    expect(screen.getByRole('button', { name: 'Reset password' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Disable' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Manage staff@example.test' }))
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument()
  })

  it('asks for a reason before a role changes', async () => {
    await openFirm('People')
    await manage('staff@example.test', 'Change role')
    fireEvent.change(screen.getByLabelText('New role'), { target: { value: 'READ_ONLY' } })
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled()
    why('reviewing')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/members/m2/role', { role: 'READ_ONLY', reason: 'reviewing' }))
  })

  it('shows a password reset link once, after a reason', async () => {
    await openFirm('People')
    await manage('staff@example.test', 'Reset password')
    why('forgot')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('https://app.example.test/reset/abc')).toBeInTheDocument()
    expect(post).toHaveBeenCalledWith('/admin-api/users/u2/reset-password', { reason: 'forgot' })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByText('https://app.example.test/reset/abc')).toBeNull()
  })

  it('keeps the form open and says what went wrong when a change is refused', async () => {
    vi.mocked(post).mockRejectedValue(new Error('The firm needs at least one administrator.'))
    await openFirm('People')
    await manage('staff@example.test', 'Remove')
    why('left')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('at least one administrator')
    expect(screen.getByLabelText('Reason, kept permanently')).toHaveValue('left')
  })

  it('saves limits with a reason, leaving an emptied limit as no limit', async () => {
    await openFirm('Access and limits')
    fireEvent.change(await screen.findByLabelText('People allowed'), { target: { value: '' } })
    const form = screen.getByRole('form', { name: 'Save limits' })
    fireEvent.change(within(form).getByLabelText('Reason, kept permanently'), { target: { value: 'upgrade' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save limits' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/limits', { max_members: '', max_clients: '', trial_ends_on: '', reason: 'upgrade' }))
  })

  it('makes a firm read-only with a message and a last day', async () => {
    await openFirm('Access and limits')
    const form = await screen.findByRole('form', { name: 'Make read-only' })
    fireEvent.change(within(form).getByLabelText('Message the firm will see'), { target: { value: 'Invoice due' } })
    fireEvent.change(within(form).getByLabelText('Reason, kept permanently'), { target: { value: 'unpaid' } })
    fireEvent.click(within(form).getByRole('button'))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/access', { state: 'read_only', message: 'Invoice due', until: '', reason: 'unpaid' }))
  })

  it('opens on Home with what comes in and what needs you', async () => {
    render(<App />)
    expect(await screen.findByText('₹2,500.00')).toBeInTheDocument()
    expect(await screen.findByText('Nothing needs you right now.')).toBeInTheDocument()
  })

  it('says how a firm is doing and why', async () => {
    await openFirm()
    expect(await screen.findByText('Has never been used')).toBeInTheDocument()
    expect(screen.getByText('Watch')).toBeInTheDocument()
  })

  it('ranks the month by firm under Usage', async () => {
    location.hash = '#/usage'
    render(<App />)
    expect(await screen.findByRole('table', { name: /Firm usage/ })).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByText('$1.50').length).toBeGreaterThan(0))
    expect(screen.getByText(/counted since 1 Dec 2026/)).toBeInTheDocument()
  })

  it("shows a firm's use client by client", async () => {
    await openFirm('Usage')
    expect(await screen.findByText('Sample Client')).toBeInTheDocument()
    expect(screen.getAllByText('5.0 MB').length).toBeGreaterThan(0)
  })

  it('opens the screen its address names, so a refresh keeps your place', async () => {
    location.hash = '#/firms/f1/activity'
    render(<App />)
    expect(await screen.findByRole('tab', { name: 'Activity' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByText('people allowed: 5 to 9')).toBeInTheDocument()
    expect(screen.getByText('Changed the limits')).toBeInTheDocument()
  })
})
