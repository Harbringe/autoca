import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { Gstr1aCard } from '@/features/gst/Gstr1aCard'
import { MonthlyTax } from './MonthlyTax'
import { NineC } from './NineC'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn(), put: vi.fn(), blob: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))
vi.mock('@/features/gst/PortalConnection', () => ({ PortalConnection: () => null }))
const saveFile = vi.fn()
vi.mock('@/platform/download', () => ({ saveFile: (...a: unknown[]) => saveFile(...a) }))

const at = '/api/v1/clients/c1/gst/registrations/r1/'
function show(first: object, screenOf: ReactNode) {
  vi.mocked(raw.get).mockResolvedValue(first)
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{screenOf}</QueryClientProvider>)
}
beforeEach(() => vi.clearAllMocks())

const none = { igst: 0, cgst: 0, sgst: 0, cess: 0 }
const MONTH = {
  month: '2025-10', applies: true, why: '', due_on: '2025-11-25', fetched_at: '2025-11-20T10:00:00Z', method: '', remarks: [], nothing_needed: false, cash_balance: none, deposits: [],
  fixed: { available: true, why: '35% of the tax paid in cash for the quarter ending September 2025.', amounts: { ...none, igst: 105000 }, still: { ...none, igst: 105000 } },
  self_assessed: { available: true, why: 'The tax on the quarter so far.', amounts: { ...none, igst: 120000 }, still: { ...none, igst: 120000 } },
}

describe('MonthlyTax', () => {
  const page = <MonthlyTax clientId="c1" registration="r1" month="2025-10" otherwise={<p>The GSTR-3B</p>} />

  it('shows both ways, keeps the one chosen and says what the challan must hold', async () => {
    show(MONTH, page)
    const fixed = await screen.findByRole('group', { name: 'Fixed sum' })
    expect(fixed).toHaveTextContent('₹1,050.00')
    expect(screen.queryByRole('table', { name: 'Challan to make' })).not.toBeInTheDocument()
    vi.mocked(raw.get).mockResolvedValue({ ...MONTH, method: 'fixed' })
    vi.mocked(raw.post).mockResolvedValue({ ...MONTH, method: 'fixed' })
    await userEvent.click(within(fixed).getByRole('button', { name: 'Use this' }))
    expect(raw.post).toHaveBeenCalledWith(`${at}monthly-tax/2025-10/`, { method: 'fixed' })
    expect(await screen.findByRole('table', { name: 'Challan to make' })).toHaveTextContent('Challan total₹1,050.00')
  })

  it('says when the deposit has arrived, and asks for none when the ledger covers it', async () => {
    show({ ...MONTH, method: 'fixed', fixed: { ...MONTH.fixed, still: none }, deposits: [{ ...none, igst: 105000, date: '20/11/2025', reference: 'CPIN1' }] }, page)
    expect(await screen.findByText('This month’s deposit has reached the cash ledger.')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Deposits found' })).toHaveTextContent('IGST ₹1,050.00 (CPIN1)')
  })

  it('gives way to the GSTR-3B for a monthly filer', async () => {
    show({ ...MONTH, applies: false, fixed: null, self_assessed: null }, page)
    expect(await screen.findByText('The GSTR-3B')).toBeInTheDocument()
    expect(screen.queryByLabelText("This month's tax")).not.toBeInTheDocument()
  })
})

const NINE_C = {
  period: '2024-25', typed: {}, reasons: {}, problems: ['Give a reason for the difference in the tax (table 9).'], remarks: [], gstr9_filed: true, filed_at: null, ack_num: '',
  rows: [
    { key: '5O', table: '5O', label: 'Reasons not listed above', values: { txval: 0 }, editable: ['txval'] },
    { key: '5R', table: '5R', label: 'Un-reconciled turnover (Q less P)', values: { txval: -100000 }, editable: [] },
    { key: 'V:refund', table: 'Part V', label: 'Erroneous refund to be paid back', values: { iamt: 0 }, editable: ['iamt'] },
  ],
}

describe('NineC', () => {
  const page = <NineC clientId="c1" registration="r1" period="2024-25" />

  it('takes amounts below nought and reasons, and gives the Excel', async () => {
    show(NINE_C, page)
    vi.mocked(raw.put).mockResolvedValue(NINE_C)
    await userEvent.type(await screen.findByLabelText('Reasons not listed above: Value'), '-1000')
    await userEvent.type(screen.getByLabelText('Table 10, reason 1'), 'Tax on an advance')
    expect(screen.getByRole('button', { name: 'Download as Excel' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Keep these figures' }))
    expect(raw.put).toHaveBeenCalledWith(`${at}gstr9c/2024-25/`, { rows: { '5O': { txval: -100000 } }, reasons: { 6: [], 8: [], 10: ['Tax on an advance'], 13: [], 15: [] } })
    expect(screen.getByRole('table', { name: 'GSTR-9C Part V' })).toBeInTheDocument()
    vi.mocked(raw.blob).mockResolvedValue({ blob: new Blob(), filename: 'gstr9c-2024-25.xlsx' })
    const excel = screen.getByRole('button', { name: 'Download as Excel' })
    await waitFor(() => expect(excel).toBeEnabled())
    await userEvent.click(excel)
    await waitFor(() => expect(saveFile).toHaveBeenCalledWith('gstr9c-2024-25.xlsx', expect.any(Blob)))
  })

  it('writes down the acknowledgement only after the GSTR-9 is filed', async () => {
    show({ ...NINE_C, gstr9_filed: false }, page)
    await userEvent.type(await screen.findByLabelText('GSTR-9C acknowledgement number'), 'ac2703250000031')
    await userEvent.type(screen.getByLabelText('Filed on'), '2025-11-01')
    expect(screen.getByRole('button', { name: 'It is filed' })).toBeDisabled()
  })
})

describe('Gstr1aCard', () => {
  const page = <Gstr1aCard clientId="c1" registration="r1" month="2025-10" />
  const READY = { possible: true, why: '', items: [{ what: 'Invoice B-1', month: '2025-10', how: 'amended' }], problems: [], payload: { b2ba: [] }, on_portal: [] }

  it('lists what to enter on the portal and gives the figures', async () => {
    show(READY, page)
    expect(await screen.findByText('Invoice B-1: amended')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Download the figures' }))
    expect(saveFile).toHaveBeenCalledWith('gstr1a-2025-10.json', expect.any(Blob))
  })

  it('says what the portal’s GSTR-1A already has', async () => {
    show({ ...READY, items: [], payload: null, on_portal: [{ table: 'B2BA', rows: 1 }] }, page)
    expect(await screen.findByText('The GSTR-1A on the portal has 1 in B2BA.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})
