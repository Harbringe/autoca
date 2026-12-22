import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { clientDetail } from '@/api/queries/clients'
import { gstRegistrations } from '@/api/queries/gst'
import { ClientGst } from './ClientGst'

const can = vi.fn()
vi.mock('@/api/client', async (orig) => ({ ...(await orig<object>()), raw: { delete: vi.fn(), get: vi.fn(), post: vi.fn(), blob: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: (p: string) => can(p), me: { role: 'FIRM_ADMIN', membership_id: 'm1' } }) }))
vi.mock('@/lib/title', () => ({ usePageTitle: () => {} }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/features/shell/useFy', () => ({ useFy: () => ({ fy: 2025 }) }))

const REG = { id: 'r1', gstin: '27AAAPL1234C1Z5', state_code: '27', registration_type: 'regular', filing_frequency: 'monthly', portal_connected: true, portal_username: 'u' }
const URL = '/api/v1/clients/c1/gst/registrations/r1/sales-recon/'
const sum = (tax: number) => ({ taxable: tax * 10, tax })
const period = (month: string, over: object = {}) => ({
  month, covers: [month], fetched: false, fetched_at: null, source: 'books', status: '', undecided: 0, gstr1_filed: false, gstr3b_filed: false, gstr3b_unread: false, changed_since_sign_off: false,
  ours: sum(180000), gstr1: null, gstr1_for_3b: null, gstr3b: null, ...over,
})
const side = (taxable: number, over: object = {}) => ({ taxable, igst: taxable * 0.18, cgst: 0, sgst: 0, cess: 0, gstin: '24AAACS1234A1Z8', date: '2025-10-05', ...over })
const line = (over: object) => ({
  id: 'l1', group: 'document', what: 'Invoice S-1', party: 'Mehta Stores', status: 'differs', ours: side(1000000), portal: side(900000), differences: ['Taxable value: 9,000.00 on the portal, 10,000.00 in the books.'],
  cause: '', action: 'Amend it.', kinds: ['amend', 'fix_books', 'accept'], edit: null, decision: null, decision_stale: false, remark: '', needs_decision: true, ...over,
})
const report = (over: object = {}) => ({
  month: '2025-10', registration: { id: 'r1', gstin: REG.gstin }, fetched: true, source: 'books', covers: ['2025-10'], filed: { ack_num: 'AA1', filed_on: '2025-11-11' }, filed_3b: null, gstr3b_unread: false, iff: [],
  fetched_at: '2025-11-12T10:00:00Z', status: 'draft', signed_off_at: null, changed_since_sign_off: false, undecided: 1, counts: {}, totals: {}, lines: [line({})], gstr3b: [], gstr3b_basis: 'tables', remarks: [], ...over,
})

function show(props: { sales?: string; registration?: string }, reg: object = REG) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(gstRegistrations('c1').queryKey, [reg] as never)
  queryClient.setQueryData(clientDetail('c1').queryKey, { lead: null } as never)
  const root = createRootRoute()
  const page = createRoute({ getParentRoute: () => root, path: '/', component: () => <ClientGst clientId="c1" {...props} /> })
  const router = createRouter({ routeTree: root.addChildren([page]), history: createMemoryHistory({ initialEntries: ['/'] }) })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

/** What the server answers: the GSTINs at their own address, `answer` everywhere else. */
const serve = (answer: unknown) =>
  vi.mocked(raw.get).mockImplementation((url) => Promise.resolve(String(url).endsWith('/registrations/') ? { results: [REG], next: null } : answer) as never)

beforeEach(() => {
  vi.mocked(raw.get).mockReset()
  vi.mocked(raw.post).mockReset()
  can.mockReset().mockReturnValue(true)
})

describe('the year', () => {
  it('fetches the missing periods one after another', async () => {
    serve({ start: 2025, registration: {}, periods: [period('2025-10', { fetched: true, gstr1_filed: true, gstr1: sum(170000), undecided: 2 }), period('2025-11'), period('2025-12')] })
    vi.mocked(raw.post).mockImplementation((url) => Promise.resolve(report({ month: String(url).split('/').at(-3) })) as never)
    show({ sales: 'year' })
    expect(await screen.findByText('2 to decide')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Fetch 2 periods from the portal' }))
    await waitFor(() => expect(vi.mocked(raw.post).mock.calls.map((c) => c[0])).toEqual([`${URL}2025-11/fetch/`, `${URL}2025-12/fetch/`]))
  })

  it('stops at the first refusal and says how far it got', async () => {
    serve({ start: 2025, registration: {}, periods: [period('2025-10'), period('2025-11'), period('2025-12')] })
    vi.mocked(raw.post).mockResolvedValueOnce(report()).mockRejectedValueOnce(new Error('The portal session has ended.'))
    show({ sales: 'year' })
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch 3 periods from the portal' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('1 period fetched, then:')
    expect(raw.post).toHaveBeenCalledTimes(2)
  })

  it('asks for the OTP first when the portal is not connected', async () => {
    serve({ start: 2025, registration: {}, periods: [period('2025-10')] })
    show({ sales: 'year' }, { ...REG, portal_connected: false })
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch October 2025' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(raw.post).not.toHaveBeenCalled()
  })
})

describe('one period', () => {
  it('offers only the decisions that apply, and cannot be signed off before them', async () => {
    serve(report())
    vi.mocked(raw.post).mockImplementation(() => {
      const decided = report({ undecided: 0, lines: [line({ needs_decision: false, decision: { kind: 'amend', note: 'In November', at: '2025-11-12T10:00:00Z' } })] })
      serve(decided) // and from then on
      return Promise.resolve(decided) as never
    })
    show({ sales: '2025-10', registration: 'r1' })
    expect(await screen.findByRole('button', { name: 'Sign off' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Decide on Invoice S-1' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getAllByRole('radio')).toHaveLength(4)
    expect(within(dialog).queryByText('Add it in a later GSTR-1')).toBeNull()
    await userEvent.click(within(dialog).getByRole('radio', { name: /Amend it in a later GSTR-1/ }))
    await userEvent.type(within(dialog).getByRole('textbox'), 'In November')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith(`${URL}2025-10/decisions/`, { line: 'l1', kind: 'amend', note: 'In November' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Sign off' })).toBeEnabled())
  })

  it('is read-only once signed off, and says when the books have moved', async () => {
    serve(report({ status: 'signed_off', signed_off_at: '2025-12-01T10:00:00Z', changed_since_sign_off: true, undecided: 0, lines: [line({ status: 'matched', needs_decision: false, kinds: [], differences: [] })] }))
    show({ sales: '2025-10', registration: 'r1' })
    expect(await screen.findByText(/The books have changed since this was signed off/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Sign off' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Fetch again' })).toBeNull()
  })

  it('offers to fetch a period that has not been', async () => {
    serve({ fetched: false })
    show({ sales: '2025-10', registration: 'r1' })
    expect(await screen.findByRole('button', { name: 'Fetch from the GST portal' })).toBeEnabled()
  })
})
