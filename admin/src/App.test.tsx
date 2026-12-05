import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { get, post } from './api'
import { App } from './App'

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), get: vi.fn(), post: vi.fn() }))

const FIRM = { id: 'f1', name: 'Sample Firm', is_active: true, people: 2, pending_invites: 0, clients: 3, last_activity: null }
const OWNER = { membership_id: 'm1', user_id: 'u1', firm_id: 'f1', firm_name: 'Sample Firm', email: 'owner@example.test', full_name: '', role: 'FIRM_ADMIN', is_active: true, is_owner: true }
const STAFF = { ...OWNER, membership_id: 'm2', user_id: 'u2', email: 'staff@example.test', role: 'STAFF', is_owner: false }

const ZERO = { requests: 0, errors: 0, cpu_ms: 0, db_ms: 0, db_queries: 0, bytes_in: 0, bytes_out: 0, jobs: 0, jobs_failed: 0, job_ms: 0, job_cpu_ms: 0, uploads: 0, edits: 0, deletes: 0, ai_calls: 0, ai_failed: 0, ai_tokens: 0, ai_cost_micro_usd: 0, storage_bytes: 0 }
const USAGE = { ...ZERO, firm_id: 'f1', name: 'Sample Firm', billable_clients: 2, ai_cost_micro_usd: 1_500_000, requests: 1234 }

function serve(path: string) {
  if (path === '/admin-api/me') return Promise.resolve({ email: 'op@example.test' })
  if (path === '/admin-api/firms') return Promise.resolve({ firms: [FIRM] })
  if (path.startsWith('/admin-api/usage')) return Promise.resolve({ month: '2026-12', since: '2026-12-01', firms: [USAGE], days: [] })
  if (path === '/admin-api/jobs') return Promise.resolve({ jobs: [] })
  if (path.startsWith('/admin-api/firms/f1/usage')) return Promise.resolve({ clients: [{ ...ZERO, client_id: 'c1', name: 'Sample Client', billable: true, uploads: 3, storage_bytes: 5 * 1024 * 1024 }] })
  if (path === '/admin-api/firms/f1') return Promise.resolve({ firm: FIRM, people: [OWNER, STAFF], invites: [], clients: [], limits: { max_members: 5, max_clients: null, trial_ends_on: null } })
  return Promise.resolve({ actions: [], requests: [] })
}

async function openFirm() {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Firms' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Sample Firm' }))
  await screen.findByRole('heading', { name: /Sample Firm/ })
}

describe('admin app', () => {
  beforeEach(() => {
    vi.mocked(get).mockReset().mockImplementation(serve as never)
    vi.mocked(post).mockReset().mockResolvedValue({ link: 'https://app.example.test/reset/abc' } as never)
  })

  it('disables a firm only once a reason is given, with the message their people will see', async () => {
    await openFirm()
    fireEvent.click(screen.getByRole('button', { name: 'Disable firm' }))
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reason, kept permanently'), { target: { value: 'unpaid' } })
    fireEvent.change(screen.getByLabelText('Message the firm will see'), { target: { value: 'Please contact us' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/disable', { reason: 'unpaid', message: 'Please contact us' }))
  })

  it('offers no way to remove or disable a firm owner', async () => {
    await openFirm()
    expect(screen.getAllByRole('button', { name: 'Remove' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Disable' })).toHaveLength(1)
  })

  it('asks for a reason before a role changes', async () => {
    await openFirm()
    fireEvent.change(screen.getByLabelText('Role of staff@example.test'), { target: { value: 'READ_ONLY' } })
    expect(post).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Reason, kept permanently'), { target: { value: 'reviewing' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/members/m2/role', { role: 'READ_ONLY', reason: 'reviewing' }))
  })

  it('saves limits with a reason, leaving an emptied limit as no limit', async () => {
    await openFirm()
    fireEvent.change(screen.getByLabelText('People allowed'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('Why the change'), { target: { value: 'upgrade' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save limits' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/firms/f1/limits', { max_members: '', max_clients: '', trial_ends_on: '', reason: 'upgrade' }))
  })

  it('opens on Home with the month ranked by firm', async () => {
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Sample Firm' })).toBeInTheDocument()
    expect(screen.getAllByText('$1.50').length).toBeGreaterThan(0)
    expect(screen.getByText(/counted since 2026-12-01/)).toBeInTheDocument()
  })

  it("shows a firm's use client by client", async () => {
    await openFirm()
    fireEvent.click(screen.getByRole('tab', { name: 'Usage' }))
    expect(await screen.findByText('Sample Client')).toBeInTheDocument()
    expect(screen.getAllByText('5.0 MB').length).toBeGreaterThan(0)
  })

  it('shows a password reset link once, after a reason', async () => {
    await openFirm()
    fireEvent.click(screen.getAllByRole('button', { name: 'Reset password' })[1]!)
    fireEvent.change(screen.getByLabelText('Reason, kept permanently'), { target: { value: 'forgot' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('https://app.example.test/reset/abc')).toBeInTheDocument()
    expect(post).toHaveBeenCalledWith('/admin-api/users/u2/reset-password', { reason: 'forgot' })
  })
})
