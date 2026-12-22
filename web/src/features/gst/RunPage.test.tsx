import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { clientDetail } from '@/api/queries/clients'
import { gstRun } from '@/api/queries/gst'
import type { GstLine } from '@/api/types'
import { RunPage } from './RunPage'

const post = vi.fn()
const can = vi.fn()
vi.mock('@/api/client', async (orig) => ({ ...(await orig<object>()), raw: { post: (...a: unknown[]) => post(...a), get: vi.fn(), delete: vi.fn(), blob: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: (p: string) => can(p), me: { role: 'FIRM_ADMIN', membership_id: 'm' } }) }))
vi.mock('@/lib/title', () => ({ usePageTitle: () => {} }))

const line = (over: Partial<GstLine>): GstLine => ({
  match: 'm1', status: 'Matched', note: false, supplier: 'North Textiles', supplier_key: 'NORTH TEXTILES', gstin: '27AAAPL1234C1ZE', number: '402',
  portal_date: '2026-08-03', books_date: '2026-08-03', portal_taxable_paise: 100000, portal_tax_paise: 5000, books_taxable_paise: 100000, books_tax_paise: 5000,
  remarks: '', source: 'Purchase register', portal_rcm: false, decision: null, needs_decision: false, edit: null, ...over,
})

const LINES = [
  line({}),
  line({ match: 'm2', status: 'Mismatch - Tax', number: 'LR-2832', needs_decision: true, books_tax_paise: 30550, remarks: 'Tax differs' }),
  line({ match: 'm3', status: 'Matched', number: 'CN-1', note: true, portal_tax_paise: -900, books_tax_paise: -900 }),
]

const REPORT = {
  id: 'run1',
  registration: { id: 'r1', gstin: '27AAAPL1234C1ZE', state_code: '27', filing_frequency: 'monthly' },
  period_start: '2026-08-01', covers_from: '2026-08-01', covers_to: '2026-08-31', status: 'draft', signed_off_at: null,
  has_register: true, register_from_books: true, register_note: '', has_portal: true, register_rows: 2, portal_rows: 3, portal_fetched: true,
  summary: { counts: {}, eligible_paise: 5000, blocked_paise: 0, ineligible_paise: 30550, rcm_liability_paise: 0, unclaimed_in_2b_paise: 0, unresolved: 1 },
  gstr3b: [], groups: [{ kind: 'matched', title: 'Matched', count: 1, rows: [] }], actions: [], lines: LINES,
}

function setup(report: object = REPORT) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false }, mutations: { retry: false } } })
  queryClient.setQueryData(gstRun('c1', 'run1').queryKey, report as never)
  queryClient.setQueryData(clientDetail('c1').queryKey, { lead: null } as never)
  const root = createRootRoute()
  const page = createRoute({ getParentRoute: () => root, path: '/', component: () => <RunPage clientId="c1" runId="run1" /> })
  const router = createRouter({ routeTree: root.addChildren([page]), history: createMemoryHistory({ initialEntries: ['/'] }) })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  post.mockReset()
  post.mockResolvedValue(REPORT)
  can.mockReset()
  can.mockReturnValue(true)
})

describe('a matched run', () => {
  it('opens on the summary, with the files tucked away and what is left to decide', async () => {
    setup()
    expect(await screen.findByRole('tab', { name: 'Summary' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('1 to decide before sign-off')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Steps' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Files and matching' }))
    expect(screen.getByRole('heading', { name: 'Steps' })).toBeInTheDocument()
  })

  it('goes from a summary line to those invoices', async () => {
    setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Show Mismatch - Tax' }))
    expect(screen.getByRole('tab', { name: 'Invoices' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('LR-2832')).toBeInTheDocument()
    expect(screen.queryByText('402')).toBeNull()
    expect(screen.getByRole('button', { name: 'Decide on LR-2832' })).toBeInTheDocument()
  })

  it('keeps credit notes on their own tab', async () => {
    setup()
    await userEvent.click(await screen.findByRole('tab', { name: 'Invoices' }))
    expect(screen.queryByText('CN-1')).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: 'Credit notes' }))
    expect(screen.getByText('CN-1')).toBeInTheDocument()
  })

  it('saves a typed remark only when asked, and says it is kept for good', async () => {
    setup()
    await userEvent.click(await screen.findByRole('tab', { name: 'Invoices' }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit remark for LR-2832' }))
    const box = screen.getByRole('textbox', { name: 'Remark for LR-2832' })
    expect(screen.getByText(/kept for good/)).toBeInTheDocument()
    await userEvent.clear(box)
    await userEvent.type(box, 'Asked for a copy')
    expect(post).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Save remark' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/clients/c1/gst/runs/run1/decisions/', { match: 'm2', kind: 'note', note: 'Asked for a copy' }))
  })

  it('offers no remark editing to someone who cannot prepare returns', async () => {
    can.mockImplementation((p: string) => p !== 'gst.prepare')
    setup()
    await userEvent.click(await screen.findByRole('tab', { name: 'Invoices' }))
    expect(screen.queryByRole('button', { name: /Edit remark/ })).toBeNull()
  })

  it('shows suppliers with the difference between portal and books', async () => {
    setup()
    await userEvent.click(await screen.findByRole('tab', { name: 'Supplier-wise' }))
    const table = screen.getByRole('table')
    expect(within(table).getByText('NORTH TEXTILES')).toBeInTheDocument()
  })

  it('shows the steps straight away when nothing has been matched', async () => {
    setup({ ...REPORT, groups: [], lines: [], has_portal: false })
    expect(await screen.findByRole('heading', { name: 'Steps' })).toBeInTheDocument()
    expect(screen.queryByRole('tab')).toBeNull()
  })
})

describe('what is already in', () => {
  const unmatched = { ...REPORT, groups: [], lines: [], has_register: false, register_from_books: false }

  it('says GSTR-2B was fetched and asks for it again only when told to', async () => {
    setup(unmatched)
    expect(await screen.findByText('Fetched from the GST portal: 3 invoices.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /GSTR-2B$|Fetch from/ })).toHaveAccessibleName('Change the GSTR-2B')
    await userEvent.click(screen.getByRole('button', { name: 'Change the GSTR-2B' }))
    expect(screen.getByRole('button', { name: 'Replace GSTR-2B' })).toBeInTheDocument()
  })

  it('matches by itself once the second side is in', async () => {
    post.mockImplementation((url: string) => Promise.resolve(url.endsWith('register-from-books/') ? { rows: 2, unassigned: 0, run: { ...unmatched, has_register: true, register_from_books: true } } : REPORT))
    setup(unmatched)
    await userEvent.click(await screen.findByRole('button', { name: 'Use the books' }))
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/api/v1/clients/c1/gst/runs/run1/reconcile/'))
    expect(await screen.findByRole('tab', { name: 'Summary' })).toBeInTheDocument()
  })
})

describe('a long run', () => {
  const many = Array.from({ length: 60 }, (_, i) => line({ match: `x${i}`, number: `INV-${String(i + 1).padStart(3, '0')}`, supplier: `Supplier ${i}`, supplier_key: `SUPPLIER ${String(i + 1).padStart(3, '0')}`, status: i < 30 ? 'Matched' : 'In books only - not on portal' }))

  it('shows a page of invoices at a time and goes back to the first page when the filter changes', async () => {
    setup({ ...REPORT, lines: many })
    await userEvent.click(await screen.findByRole('tab', { name: 'Invoices' }))
    expect(screen.getByText('INV-025')).toBeInTheDocument()
    expect(screen.queryByText('INV-026')).toBeNull()
    expect(screen.getByText('Showing 1–25 of 60')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText('INV-026')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Matched/ }))
    expect(screen.getByText('Showing 1–25 of 30')).toBeInTheDocument()
  })

  it('pages the suppliers too, and the summary still adds up every line', async () => {
    setup({ ...REPORT, lines: many })
    expect(await screen.findByRole('button', { name: 'Show Matched' })).toBeInTheDocument()
    expect(screen.getAllByText('60').length).toBeGreaterThan(0)
    await userEvent.click(screen.getByRole('tab', { name: 'Supplier-wise' }))
    expect(screen.getByText('Showing 1–25 of 60')).toBeInTheDocument()
  })
})
