import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { bankAccounts, statements } from '@/api/queries/clients'
import { StatementsScreen } from './StatementsScreen'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(() => new Promise(() => {})) } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ me: { permissions: [] }, can: () => true }) }))
vi.mock('./UploadDialog', () => ({ useUpload: () => ({ open: vi.fn() }), OpeningBalance: () => null }))
vi.mock('./PartiesFound', () => ({ PartiesFound: () => null }))
vi.mock('@/features/assistant/AssistantStrip', () => ({ AssistantStrip: () => null }))
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<object>()), Link: ({ children, ...p }: { children: React.ReactNode; 'aria-label'?: string }) => <a href="#x" aria-label={p['aria-label']}>{children}</a> }))

const statement = (m: number) => ({
  id: `s${m}`, bank_account: 'b1', bank_account_label: 'HDFC 1234', period_start: `2025-${String(m).padStart(2, '0')}-01`, period_end: `2025-${String(m).padStart(2, '0')}-28`, transaction_count: 12 + m,
  document: { original_filename: `month-${m}.pdf` }, opening_balance_paise: 0, total_debit_paise: m * 100_000, total_credit_paise: 0, closing_balance_paise: 0,
  opening_balance_display: '₹0.00', total_debit_display: `₹${m},000.00`, total_credit_display: '₹0.00', closing_balance_display: '₹0.00',
})

it('lists an account’s statements newest first, searchable, and opens the rows of one a page from the server at a time', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(bankAccounts('c1').queryKey, { results: [{ id: 'b1', label: 'HDFC 1234', ledger_name: 'HDFC', has_opening_balance: true, opening_balance_display: '₹0.00' }] } as never)
  client.setQueryData(statements('c1').queryKey, { results: Array.from({ length: 12 }, (_, i) => statement(i + 1)) } as never)
  render(<QueryClientProvider client={client}><StatementsScreen clientId="c1" /></QueryClientProvider>)
  const table = await screen.findByRole('table', { name: 'Statements of HDFC 1234' })
  expect(within(table).getAllByText(/month-\d+\.pdf/)).toHaveLength(10)
  expect(within(table).getAllByText(/month-/)[0]).toHaveTextContent('month-12.pdf')
  await userEvent.type(screen.getByLabelText('Search Period'), 'month-3')
  expect(within(table).getAllByText(/month-/)).toHaveLength(1)

  vi.mocked(raw.get).mockResolvedValue({ count: 15, next: 'x', previous: null, results: [{ id: 1, row_number: 1, value_date: '2025-03-02', narration: 'UPI/Rent', is_debit: true, amount_paise: 5000, amount_display: '₹50.00', balance_paise: 9000, balance_display: '₹90.00' }] })
  await userEvent.click(within(table).getByRole('button', { name: /^Rows of the statement 01-03-2025/ }))
  const rows = await screen.findByRole('table', { name: 'Rows of the HDFC 1234 statement' })
  expect(within(rows).getByText('UPI/Rent')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Page 2' }))
  expect(vi.mocked(raw.get)).toHaveBeenLastCalledWith(expect.stringContaining('/s3/transactions/'), { page: 2, page_size: 10 })
})
