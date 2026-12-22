import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { ReturnForm, SheetRow } from '@/api/queries/gstReturns'
import { figuresOf, groups } from './figures'
import { PortalReturn } from './PortalReturn'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
const session = { senior: true }
vi.mock('@/session/session', () => ({ useSession: () => ({ can: (p: string) => p !== 'gst.sign_off' || session.senior }) }))
vi.mock('@/features/gst/PortalConnection', () => ({ PortalConnection: () => null }))

const GSTIN = '27AAAAA0000A1Z5'
const APPROVE = 'a'.repeat(64)
const ROWS: SheetRow[] = [
  { key: '3.1a', table: '3.1(a)', label: 'Taxable sales', values: { txval: 1000000, iamt: 180000 }, editable: [] },
  { key: 'impg', table: '4(A)(1)', label: 'Import of goods', values: { iamt: 0, csamt: 0 }, editable: ['iamt', 'csamt'] },
  { key: 'nongst', table: '5', label: 'Non-GST purchases', values: { inter: 0, intra: 0 }, editable: ['inter', 'intra'] },
]
const state = (over: object = {}) => ({
  form: 'gstr3b', period: '2025-10', enabled: true, status: '', is_nil: false, nil_possible: false, rows: ROWS, typed: {}, problems: [], remarks: [], books_changed: false,
  fetched_at: null, saved_at: null, paid_at: null, payment: null, filed_at: null, ack_num: '', ...over,
})
const PLAN = { approve: APPROVE, credit: [{ head: 'igst', from: 'cgst', paise: 30000 }], cash: [{ head: 'igst', kind: 'tax', paise: 150000, reverse_charge: false }], short: [], rule_86b: false }
const at = '/api/v1/clients/c1/gst/registrations/r1/returns/gstr3b/2025-10/'

function show(first: object, form: ReturnForm = 'gstr3b', period = '2025-10') {
  vi.mocked(raw.get).mockResolvedValue(first)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PortalReturn clientId="c1" registration={{ id: 'r1', gstin: GSTIN }} form={form} period={period} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  session.senior = true
})

describe('PortalReturn', () => {
  it('pays only the split that was shown, once it is approved', async () => {
    show(state({ status: 'SAVED', saved_at: '2025-11-12T10:00:00Z' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'SAVED', portal_state: 'processed', errors: [], differences: [], to_pay: PLAN }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByText('IGST with CGST credit')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'File GSTR-3B' })).not.toBeInTheDocument()
    const pay = screen.getByRole('button', { name: 'Pay the tax' })
    expect(pay).toBeDisabled()
    await userEvent.click(screen.getByLabelText('I approve exactly this split'))
    await userEvent.click(pay)
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith(`${at}pay/`, { approve: APPROVE, rule_86b: false }))
  })

  it('asks for a challan when the cash ledger is short, and offers no payment', async () => {
    show(state({ status: 'SAVED' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'SAVED', portal_state: 'processed', to_pay: { ...PLAN, short: [{ head: 'igst', kind: 'tax', short_paise: 5000 }] } }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Challan total₹50.00')
    expect(screen.queryByRole('button', { name: 'Pay the tax' })).not.toBeInTheDocument()
  })

  it('does not offer paying or filing to a junior', async () => {
    session.senior = false
    show(state({ status: 'SAVED' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'SAVED', portal_state: 'processed', to_pay: PLAN }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByText('IGST with CGST credit')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pay the tax' })).not.toBeInTheDocument()
  })

  it('files a paid return only once the GSTIN is typed again', async () => {
    show(state({ status: 'PAID', paid_at: '2025-11-13T10:00:00Z', payment: PLAN }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'FILED', ack_num: 'AA3' }))
    await userEvent.type(await screen.findByLabelText("GSTR-3B: signatory's PAN"), 'abcde1234f')
    await userEvent.type(screen.getByLabelText('GSTR-3B: OTP'), '123456')
    const file = screen.getByRole('button', { name: 'File GSTR-3B' })
    expect(file).toBeDisabled()
    await userEvent.type(screen.getByLabelText('GSTR-3B: type the GSTIN to confirm'), GSTIN)
    await userEvent.click(file)
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith(`${at}file/`, { pan: 'ABCDE1234F', otp: '123456', gstin: GSTIN }))
  })

  it('keeps what is typed, with what was typed before, and holds the portal back until it is kept', async () => {
    show(state({ typed: { 'comp:24': { txval: 100 } } }))
    vi.mocked(raw.put).mockResolvedValue(state())
    await userEvent.click(await screen.findByRole('button', { name: 'Show the return’s rows' }))
    await userEvent.type(screen.getByLabelText('Import of goods: IGST'), '1500.50')
    expect(screen.getByRole('button', { name: 'Save on the portal' })).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Non-GST purchases: Within the state'), '20')
    await userEvent.type(screen.getByLabelText('State code for table 3.2'), '29')
    await userEvent.click(screen.getByRole('button', { name: 'Add the state' }))
    await userEvent.type(screen.getByLabelText('comp:29: Value'), '10')
    await userEvent.click(screen.getByRole('button', { name: 'Keep these figures' }))
    await waitFor(() => expect(raw.put).toHaveBeenCalledWith(at, { rows: { 'comp:24': { txval: 100 }, impg: { iamt: 150050 }, nongst: { intra: 2000 }, 'comp:29': { txval: 1000 } } }))
  })

  it('brings the portal’s figures for a GSTR-9 even where filing is off', async () => {
    show(state({ form: 'gstr9', period: '2024-25', enabled: false, rows: [] }), 'gstr9', '2024-25')
    vi.mocked(raw.post).mockResolvedValue(state({ form: 'gstr9', enabled: false, fetched_at: '2025-12-01T10:00:00Z' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Bring the portal’s figures' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith('/api/v1/clients/c1/gst/registrations/r1/returns/gstr9/2024-25/fetch/', {}))
    expect(screen.queryByRole('button', { name: 'Save on the portal' })).not.toBeInTheDocument()
  })
})

describe('the sheet', () => {
  it('puts rows under their table', () => {
    expect(groups([...ROWS, { ...ROWS[0]!, key: '3.1b', table: '3.1(b)' }]).map(([name, rows]) => [name, rows.length])).toEqual([['3.1', 2], ['4', 1], ['5', 1]])
  })

  it('drops an emptied box and refuses words and amounts below nought', () => {
    expect(figuresOf({ a: { iamt: 5, camt: 7 } }, { 'a|iamt': '' })).toEqual({ a: { camt: 7 } })
    expect(figuresOf({ a: { iamt: 5 } }, { 'a|iamt': ' ' })).toEqual({})
    expect(figuresOf({}, { 'a|iamt': 'many' })).toBeNull()
    expect(figuresOf({}, { 'a|iamt': '-5' })).toBeNull()
  })

  it('sets a return below nothing off, and says what the portal keeps for later', async () => {
    show(state({ status: 'SAVED' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'SAVED', portal_state: 'processed', to_pay: { approve: APPROVE, credit: [], cash: [], short: [], carried: [{ head: 'igst', kind: 'tax', paise: 72000 }] } }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByText(/Below nothing, kept by the portal/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Set the return off' })).toBeDisabled()
  })

  it('asks which months the tax belongs to before it offers filing', async () => {
    const paid = { status: 'PAID', paid_at: '2026-03-20T10:00:00Z', payment: {} }
    show(state({ ...paid, breakup_needed: true }))
    expect(await screen.findByText(/Compare with the portal once more/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'File GSTR-3B' })).not.toBeInTheDocument()
    const rows = [{ month: '2025-10', igst: 18000, cgst: 0, sgst: 0, cess: 0 }]
    vi.mocked(raw.post).mockResolvedValue(state({ ...paid, breakup_needed: true, breakup: { confirmed_at: null, from_portal: false, rows } }))
    await userEvent.click(screen.getByRole('button', { name: 'Compare with the portal' }))
    const igst = await screen.findByLabelText('IGST, row 1')
    await userEvent.clear(igst)
    await userEvent.type(igst, '100')
    await userEvent.click(screen.getByRole('button', { name: 'Add a month' }))
    await userEvent.type(screen.getByLabelText('Month, row 2'), '2025-09')
    await userEvent.type(screen.getByLabelText('IGST, row 2'), '80')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm the months' }))
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith(`${at}breakup/`, { rows: [{ ...rows[0], igst: 10000 }, { ...rows[0], month: '2025-09', igst: 8000 }] }))
  })

  it('files a GSTR-9 with a late fee only once the fee is approved, and sends what was approved', async () => {
    show(state({ form: 'gstr9', period: '2024-25', status: 'PROCEEDED' }), 'gstr9', '2024-25')
    const fee = { approve: APPROVE, cash: [{ head: 'cgst', kind: 'late fee', paise: 440000 }], credit: [], short: [] }
    vi.mocked(raw.post).mockResolvedValue(state({ form: 'gstr9', status: 'PROCEEDED', portal_state: 'processed', to_pay: fee }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByText('₹4,400.00')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText("GSTR-9: signatory's PAN"), 'AAAAA0000A')
    await userEvent.type(screen.getByLabelText('GSTR-9: OTP'), '123456')
    await userEvent.type(screen.getByLabelText('GSTR-9: type the GSTIN to confirm'), GSTIN)
    expect(screen.getByRole('button', { name: 'File GSTR-9' })).toBeDisabled()
    await userEvent.click(screen.getByLabelText(/I approve this late fee/))
    await userEvent.click(screen.getByRole('button', { name: 'File GSTR-9' }))
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith(expect.stringContaining('/gstr9/2024-25/file/'), { pan: 'AAAAA0000A', otp: '123456', gstin: GSTIN, approve: APPROVE }))
  })

  it('offers a nil GSTR-9 when the year is empty', async () => {
    show(state({ form: 'gstr9', period: '2023-24', nil_possible: true }), 'gstr9', '2023-24')
    await userEvent.click(await screen.findByRole('button', { name: 'Prepare a nil return' }))
    expect(raw.post).toHaveBeenLastCalledWith(expect.stringContaining('/gstr9/2023-24/nil/'), {})
  })

  it('says a nil GSTR-9 with a late fee has to go as an ordinary return', async () => {
    show(state({ form: 'gstr9', period: '2023-24', status: 'PROCEEDED', is_nil: true, nil_possible: true }), 'gstr9', '2023-24')
    const fee = { approve: APPROVE, cash: [{ head: 'cgst', kind: 'late fee', paise: 50000 }], credit: [], short: [] }
    vi.mocked(raw.post).mockResolvedValue(state({ form: 'gstr9', status: 'PROCEEDED', is_nil: true, nil_possible: true, to_pay: fee }))
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the portal' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be filed as a nil return')
    await userEvent.type(screen.getByLabelText("GSTR-9: signatory's PAN"), 'AAAAA0000A')
    expect(screen.getByRole('button', { name: 'Send the OTP' })).toBeDisabled()
  })
})
