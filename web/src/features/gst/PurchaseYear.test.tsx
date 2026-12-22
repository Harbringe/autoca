import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { ApiError } from '@/api/errors'
import { gstRegistrations } from '@/api/queries/gst'
import { ClientGst } from './ClientGst'

const can = vi.fn()
vi.mock('@/api/client', async (orig) => ({ ...(await orig<object>()), raw: { delete: vi.fn(), get: vi.fn(), post: vi.fn(), blob: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: (p: string) => can(p), me: { role: 'FIRM_ADMIN', membership_id: 'm1' } }) }))
vi.mock('@/lib/title', () => ({ usePageTitle: () => {} }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/features/shell/useFy', () => ({ useFy: () => ({ fy: 2025 }) }))

const REG = { id: 'r1', gstin: '27AAAPL1234C1Z5', state_code: '27', registration_type: 'regular', filing_frequency: 'monthly', portal_connected: true, portal_username: 'u' }
const URL = '/api/v1/clients/c1/gst/registrations/r1/purchase-year/'
const sum = (tax: number) => ({ taxable: tax * 10, tax })
const period = (month: string, over: object = {}) => ({ month, covers: [month], after_year: false, ready: true, fetched: false, signed_off: false, run: null, source: 'books', books: sum(18000), portal: null, timing: 0, open: 0, ...over })
const line = (over: object) => ({
  id: '1', status: 'not_in_2b', open: true, supplier: 'Mehta Stores', gstin: '24AAACS1234A1Z8', number: 'INV-9', note: false, month: '2025-06', books_month: '2025-06', portal_month: null, books_date: '2025-06-10', portal_date: null,
  books_taxable: 100000, books_tax: 18000, portal_taxable: null, portal_tax: null, remark: 'Not in any GSTR-2B yet.', run: 'run1', edit: null, ...over,
})
const total = (status: string, label: string, open: boolean, count: number) => ({ status, label, open, count, books_tax: 0, portal_tax: 0 })
const year = (periods: object[], over: object = {}) => ({ start: 2025, registration: { id: 'r1', gstin: REG.gstin }, periods, missing: [], last_month: '2026-10', unassigned: 0, totals: [], lines: [], ...over })

function show(data: object, reg: object = REG) {
  vi.mocked(raw.get).mockImplementation((url) => Promise.resolve(String(url).endsWith('/registrations/') ? { results: [reg], next: null } : data) as never)
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(gstRegistrations('c1').queryKey, [reg] as never)
  const root = createRootRoute()
  const page = createRoute({ getParentRoute: () => root, path: '/', component: () => <ClientGst clientId="c1" purchases="year" /> })
  const router = createRouter({ routeTree: root.addChildren([page]), history: createMemoryHistory({ initialEntries: ['/'] }) })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}
const asked = () => vi.mocked(raw.post).mock.calls.map((c) => c[0])

beforeEach(() => {
  vi.mocked(raw.get).mockReset()
  vi.mocked(raw.post).mockReset().mockResolvedValue({ month: '', rows: 1 } as never)
  can.mockReset().mockReturnValue(true)
})

describe('fetching the full year', () => {
  const months = [period('2025-04'), period('2025-05'), period('2025-06'), period('2026-11', { ready: false, after_year: true, books: null })]

  it('goes on past a month the portal refuses, and offers that one again', async () => {
    vi.mocked(raw.post).mockImplementation((url) => (String(url).includes('2025-05') ? Promise.reject(new ApiError(409, { code: 'gst_rule', detail: 'The portal is busy.' })) : Promise.resolve({ month: '', rows: 1 })) as never)
    show(year(months))
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch full year' }))
    expect(await screen.findByText('The portal is busy.')).toBeInTheDocument()
    await waitFor(() => expect(asked()).toEqual(['2025-04', '2025-05', '2025-06'].map((m) => `${URL}${m}/fetch/`)))
    await userEvent.click(await screen.findByRole('button', { name: 'Retry May 2025' }))
    await waitFor(() => expect(asked()).toHaveLength(4))
    expect(asked()[3]).toBe(`${URL}2025-05/fetch/`)
  })

  it('stops when the portal session has ended', async () => {
    vi.mocked(raw.post).mockResolvedValueOnce({} as never).mockRejectedValueOnce(new ApiError(409, { code: 'gst_portal_sign_in', detail: 'Sign in again with a new OTP.' }))
    show(year(months))
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch full year' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('1 return period fetched, then: Sign in again with a new OTP.')
    expect(raw.post).toHaveBeenCalledTimes(2)
  })

  it('asks for the OTP first, and only fetches what is not here', async () => {
    show(year([period('2025-04', { fetched: true, portal: sum(18000) }), period('2025-05'), period('2025-06', { fetched: true, signed_off: true, portal: sum(1) })]), { ...REG, portal_connected: false })
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch the 1 left' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(raw.post).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Fetch again June 2025', hidden: true })).toBeNull()
  })

  it('is not offered to someone who may only look', async () => {
    can.mockImplementation((p: string) => p === 'gst.view')
    show(year(months))
    expect(await screen.findByText('April 2025')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Fetch/ })).toBeNull()
  })
})

describe('the differences', () => {
  const data = year([period('2025-06', { fetched: true, portal: sum(0), open: 1 })], {
    missing: ['2025-07'],
    totals: [total('matched', 'Matched', false, 40), total('other_month', 'Found in another month', false, 1), total('not_in_2b', 'Not in GSTR-2B', true, 1)],
    lines: [line({ id: '0', status: 'other_month', open: false, number: 'INV-2', books_month: '2026-03', portal_month: '2026-05' }), line({})],
  })


  it('shows what is open, warns of months not fetched, and lists the rest on request', async () => {
    show(data)
    expect(await screen.findByText('1 difference still open')).toBeInTheDocument()
    expect(screen.getByText(/1 return period not fetched/)).toBeInTheDocument()
    const table = screen.getByRole('table', { name: /Documents/ })
    expect(within(table).getByText('INV-9')).toBeInTheDocument()
    expect(within(table).queryByText('INV-2')).toBeNull()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Show' }), 'other_month')
    expect(await screen.findByText('INV-2')).toBeInTheDocument()
    expect(screen.getByText('May 2026')).toBeInTheDocument()
  })
})
