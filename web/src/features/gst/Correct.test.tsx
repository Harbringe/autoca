import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { clientDetail } from '@/api/queries/clients'
import { gstRun } from '@/api/queries/gst'
import { fromPurchase, fromSale, prefillFromGst } from './billFromGst'
import { ClientGst } from './ClientGst'

const can = vi.fn()
vi.mock('@/api/client', async (orig) => ({ ...(await orig<object>()), raw: { delete: vi.fn(), get: vi.fn(), post: vi.fn(), put: vi.fn(), blob: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: (p: string) => can(p), me: { role: 'FIRM_ADMIN', membership_id: 'm1' } }) }))
vi.mock('@/lib/title', () => ({ usePageTitle: () => {} }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const RUN = '11111111-1111-1111-1111-111111111111'
const inv = (over: object = {}) => ({
  gstin: '', invoice_no: 'A-1', invoice_date: '2026-08-04', supplier_name: 'Acme Ltd Regular', hsn: '', section: 'B2B', taxable_paise: 11875200, igst_paise: 0, cgst_paise: 1662528, sgst_paise: 1662528, cess_paise: 0, rcm: false, ...over,
})
const theirs = inv({ gstin: '27AAAPL1234C1ZE', supplier_name: 'ACME LIMITED', taxable_paise: 11875000, cgst_paise: 1662500, sgst_paise: 1662500 })
const line = (match: string, edit: object | null, over: object = {}) => ({
  match, status: 'Mismatch - Tax', note: false, supplier: 'Acme Ltd', supplier_key: 'ACME LTD', gstin: '', number: 'A-1', portal_date: '2026-08-04', books_date: '2026-08-04', portal_taxable_paise: 1, portal_tax_paise: 1,
  books_taxable_paise: 1, books_tax_paise: 1, remarks: '', source: 'Uploaded register', portal_rcm: false, decision: null, needs_decision: false, edit, ...over,
})
const row = (id: string, book: object | null, portal: object | null) => ({
  id, itc_status: 'eligible', eligible_paise: 0, ineligible_paise: 0, cause: '', action: '', timing: false, differences: {}, book, portal, decision: null, edits: [],
})
const report = (lines: object[], rows: object[]) => ({
  id: RUN, registration: { id: 'r1', gstin: '27AAAPL9999C1ZE', state_code: '27', filing_frequency: 'monthly' }, period_start: '2026-08-01', covers_from: '2026-08-01', covers_to: '2026-08-31', status: 'draft', signed_off_at: null,
  has_register: true, register_from_books: false, register_note: '', has_portal: true,
  summary: { counts: {}, eligible_paise: 0, blocked_paise: 0, ineligible_paise: 0, rcm_liability_paise: 0, unclaimed_in_2b_paise: 0, unresolved: 0 }, gstr3b: [], groups: [{ kind: 'amount_mismatch', title: 'Differs', count: rows.length, rows }], actions: [], lines,
})

function show(data: object, refresh?: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(gstRun('c1', RUN).queryKey, data as never)
  queryClient.setQueryData(clientDetail('c1').queryKey, { lead: null } as never)
  const root = createRootRoute()
  const page = createRoute({ getParentRoute: () => root, path: '/clients/$clientId/gst', component: () => <ClientGst clientId="c1" runId={RUN} refresh={refresh} /> })
  const bill = createRoute({ getParentRoute: () => root, path: '/clients/$clientId/bills/$itemId', component: () => <p>The bill page</p> })
  const router = createRouter({ routeTree: root.addChildren([page, bill]), history: createMemoryHistory({ initialEntries: [`/clients/c1/gst?run=${RUN}`] }) })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}
const openInvoices = async () => userEvent.click(await screen.findByRole('tab', { name: 'Invoices' }))

beforeEach(() => {
  for (const f of [raw.get, raw.post, raw.put]) vi.mocked(f).mockReset()
  can.mockReset().mockReturnValue(true)
})

describe('correcting a difference', () => {
  const uploaded = report([line('m1', { how: 'row', id: 'row1', run: RUN })], [row('m1', inv(), theirs)])

  it('edits a bill of the uploaded register beside GSTR-2B, and can copy its figures', async () => {
    vi.mocked(raw.put).mockResolvedValue(uploaded as never)
    show(uploaded)
    await openInvoices()
    await userEvent.click(screen.getByRole('button', { name: 'Edit: A-1' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit bill A-1' })
    expect(within(dialog).getByText(/in AutoCA only/)).toBeInTheDocument()
    expect(within(dialog).getByRole('textbox', { name: 'Taxable value ₹' })).toHaveValue('118752.00')
    await userEvent.click(within(dialog).getByRole('button', { name: /Copy GSTR-2B/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save and match again' }))
    await waitFor(() =>
      expect(raw.put).toHaveBeenCalledWith(`/api/v1/clients/c1/gst/runs/${RUN}/register-rows/row1/`, {
        supplier_name: 'Acme Ltd Regular', gstin: '27AAAPL1234C1ZE', invoice_no: 'A-1', invoice_date: '2026-08-04', taxable_paise: 11875000, igst_paise: 0, cgst_paise: 1662500, sgst_paise: 1662500, cess_paise: 0,
      }),
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('shows both halves of a bill its GSTIN kept apart, from either line', async () => {
    const lines = [line('m1', { how: 'row', id: 'row1', run: RUN, twin: 'm2' }), line('m2', { how: 'row', id: 'row1', run: RUN, twin: 'm1' }, { number: 'a-1' })]
    show(report(lines, [row('m1', inv(), null), row('m2', null, { ...theirs, invoice_no: 'a-1' })]))
    await openInvoices()
    await userEvent.click(screen.getByRole('button', { name: 'Edit: a-1' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Edit bill A-1' }))
    expect(dialog.getByText('27AAAPL1234C1ZE')).toBeInTheDocument()
    expect(dialog.getByRole('textbox', { name: 'Supplier' })).toHaveValue('Acme Ltd Regular')
  })

  it('sends nothing when an amount cannot be read', async () => {
    show(uploaded)
    await openInvoices()
    await userEvent.click(screen.getByRole('button', { name: 'Edit: A-1' }))
    const box = await screen.findByRole('textbox', { name: 'CGST ₹' })
    await userEvent.clear(box)
    await userEvent.type(box, '12.345')
    await userEvent.click(screen.getByRole('button', { name: 'Save and match again' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter an amount')
    expect(raw.put).not.toHaveBeenCalled()
  })

  it('opens a booked bill on its own page, to come back from', async () => {
    const router = show(report([line('m1', { how: 'bill', id: 'b1', run: RUN })], [row('m1', inv(), theirs)]))
    await openInvoices()
    await userEvent.click(screen.getByRole('button', { name: 'Edit bill: A-1' }))
    expect(await screen.findByText('The bill page')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/clients/c1/bills/b1')
    expect(router.state.location.search).toMatchObject({ as: 'bill', back: `run=${RUN}`, run: RUN })
  })

  it('carries a bill the books do not have to a new form, without naming the party in the address', async () => {
    const router = show(report([line('m1', { how: 'new_bill', id: null, run: RUN })], [row('m1', null, theirs)]))
    await openInvoices()
    await userEvent.click(screen.getByRole('button', { name: 'Book it: A-1' }))
    await screen.findByText('The bill page')
    expect(router.state.location.href).not.toMatch(/ACME|27AAAPL1234C1ZE/)
    expect((router.state.location.state as { billFromGst?: object }).billFromGst).toMatchObject({ kind: 'PURCHASE', name: 'ACME LIMITED', taxable: 11875000 })
  })

  it('offers nothing to someone who may only look, or on a signed-off line', async () => {
    can.mockImplementation((p: string) => p === 'gst.view')
    show(uploaded)
    await openInvoices()
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull()
  })

  it('takes the register from the books again after a bill was corrected, once', async () => {
    const booked = { ...uploaded, register_from_books: true }
    vi.mocked(raw.get).mockResolvedValue(booked as never)
    vi.mocked(raw.post).mockImplementation((url) => Promise.resolve(String(url).endsWith('register-from-books/') ? { rows: 1, unassigned: 0, run: booked } : booked) as never)
    show(booked, RUN)
    await waitFor(() => expect(raw.post).toHaveBeenCalledTimes(2))
    expect(vi.mocked(raw.post).mock.calls.map((c) => c[0])).toEqual(['register-from-books/', 'reconcile/'].map((p) => `/api/v1/clients/c1/gst/runs/${RUN}/${p}`))
  })

  it('never replaces an uploaded register, whatever the address says', async () => {
    vi.mocked(raw.get).mockResolvedValue(uploaded as never)
    const router = show(uploaded, RUN)
    await waitFor(() => expect(raw.get).toHaveBeenCalled())
    await waitFor(() => expect(router.state.location.search).not.toHaveProperty('refresh'))
    expect(raw.post).not.toHaveBeenCalled()
  })
})

describe('the bill a difference turns into', () => {
  const blank = { kind: 'PURCHASE' as const, reference: '', cgstPaise: 0, sgstPaise: 0, igstPaise: 0, cessPaise: 0, roundOffPaise: 0 }

  it("books a supplier's credit note as our debit note, and a sale's credit note with positive amounts", () => {
    expect(fromPurchase(inv({ section: 'CDN' }) as never, 'X').kind).toBe('DEBIT_NOTE')
    expect(fromSale({ taxable: -100, igst: -18, cgst: 0, sgst: 0, cess: 0, number: 'C-1' }, 'Mehta', true, 'X')).toMatchObject({ kind: 'CREDIT_NOTE', taxable: 100, igst: 18 })
  })

  it('keeps reverse charge', () => {
    expect(prefillFromGst(fromPurchase({ ...theirs, rcm: true } as never, 'OWN'), blank).rcm).toBe(true)
  })

  it('names the party and our own GSTIN on the form', () => {
    expect(prefillFromGst(fromPurchase(theirs as never, 'OWN'), blank)).toMatchObject({ ownGstin: 'OWN', newParty: { name: 'ACME LIMITED', gstin: '27AAAPL1234C1ZE' }, reference: 'A-1', taxablePaise: 11875000 })
  })
})
