import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { journalYear } from '@/api/queries/books'
import { bankAccounts, clientDetail } from '@/api/queries/clients'
import { setAllPageSize } from '@/lib/pageSizes'
import { DayBookScreen } from './DayBookScreen'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(() => new Promise(() => {})), post: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ me: { permissions: [] }, can: () => true }) }))
vi.mock('@/features/shell/useFy', () => ({ useFy: () => ({ fy: 2025 }) }))
vi.mock('./StockVouchers', () => ({ StockVouchers: () => null }))

const entry = (n: number, party: string, marker: string | null) => ({
  id: `e${n}`, entry_no: n, voucher_number: '', tally_number: '', voucher_type: 'Payment', type_name: '', entry_kind: 'BANK', entry_date: `2025-05-${String(n).padStart(2, '0')}`,
  financial_year: 2025, fy_label: '2025-26', narration: `Paid to ${party}`, marker, is_locked: false, source: 'RULE',
  lines: [
    { id: `${n}b`, ledger_name: 'HDFC', party_name: '', direction: 'CR', amount_paise: n * 100_000, amount_display: `₹${n},000.00` },
    { id: `${n}x`, ledger_name: party, party_name: '', direction: 'DR', amount_paise: n * 100_000, amount_display: `₹${n},000.00` },
  ],
})

function show(more: unknown[] = []) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(journalYear('c1', 2025).queryKey, [...Array.from({ length: 11 }, (_, i) => entry(i + 1, i < 2 ? 'Rent' : 'Diesel', 'AI_POSTED')), entry(12, 'Salary', null), ...more] as never)
  client.setQueryData(bankAccounts('c1').queryKey, { results: [{ ledger_name: 'HDFC' }] } as never)
  client.setQueryData(clientDetail('c1').queryKey, { id: 'c1', can_post: true } as never)
  render(<QueryClientProvider client={client}><DayBookScreen clientId="c1" /></QueryClientProvider>)
}

const marked = () => (vi.mocked(raw.post).mock.calls[0]![1] as { entries: string[] }).entries

beforeEach(() => {
  setAllPageSize(null)
  vi.mocked(raw.post).mockReset().mockResolvedValue({ marked: 1 })
})

describe('the Day Book', () => {
  it('pages the year and totals all of it', async () => {
    show()
    expect(await screen.findByText('Showing 1–10 of 12')).toBeInTheDocument()
    expect(screen.getByText('Total (12 vouchers)')).toBeInTheDocument()
    expect(screen.getByText('₹78,000.00')).toBeInTheDocument()
  })

  it('never acts on an entry that a column search has hidden', async () => {
    show()
    expect(await screen.findByRole('button', { name: 'Mark 11 assistant-posted as checked' })).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Search Particulars'), 'rent')
    expect(screen.getByRole('button', { name: 'Unpost 2 assistant-posted' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Mark 2 assistant-posted as checked' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalled())
    expect(marked()).toEqual(['e1', 'e2'])
  })

  it('acts on the ticked entries alone, and only assistant entries can be ticked', async () => {
    show()
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Payment 3' }))
    await userEvent.click(screen.getByRole('button', { name: 'Mark 1 selected as checked' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalled())
    expect(marked()).toEqual(['e3'])
    await userEvent.type(screen.getByLabelText('Search Particulars'), 'salary')
    expect(screen.queryByRole('checkbox', { name: /Select Payment/ })).not.toBeInTheDocument()
  })

  it('shows every line of a long voucher at once, so its two sides can be added up', async () => {
    const long = { ...entry(13, 'Stock', null), entry_date: '2025-04-01', lines: Array.from({ length: 11 }, (_, i) => ({ id: `l${i}`, ledger_name: `Item ${i + 1}`, party_name: '', direction: i ? 'DR' : 'CR', amount_paise: 100, amount_display: '₹1.00' })) }
    show([long])
    await userEvent.click(within(await screen.findByRole('row', { name: /01-04-2025/ })).getByRole('button', { name: /Item/ }))
    const lines = await screen.findByRole('table', { name: 'Lines of Payment No. 13' })
    expect(within(lines).getAllByText(/^Item \d+$/)).toHaveLength(11)
  })

  it('opens a voucher under its row', async () => {
    show()
    const row = await screen.findByRole('row', { name: /01-05-2025/ })
    await userEvent.click(within(row).getByRole('button', { name: /Rent/ }))
    expect(await screen.findByRole('table', { name: 'Lines of Payment No. 1' })).toBeInTheDocument()
  })
})
