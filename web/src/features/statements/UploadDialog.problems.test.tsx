import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { clientDetail } from '@/api/queries/clients'
import { UploadProvider } from './UploadDialog'

const post = vi.fn()
vi.mock('@/api/client', () => ({ raw: { post: (...a: unknown[]) => post(...a), get: async () => null } }))
vi.mock('@/api/jobs', async (orig) => ({ ...(await orig<object>()), waitForJob: async (job: unknown) => job }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

const REPEATED = '3 transactions on 15-04-2025 are in the file twice (₹1,500.00 in all).'
const GAP = 'Transactions are missing between 30-04-2025 and 20-05-2025.'
const failed = {
  id: 'j1', status: 'FAILED', progress: 0, message: '', error: 'one long paragraph', error_code: 'statement_rows_repeated_or_missing',
  result: { problems: [{ kind: 'repeated', message: REPEATED }, { kind: 'gap', message: GAP }] },
}
const cut = {
  id: 'j2', status: 'SUCCEEDED', progress: 100, message: '', error: '', error_code: '',
  result: { statement: 's1', bank_account: 'b1', is_new: true, rows_created: 148, rows_already_present: 0, needs_opening_confirmation: false, rows_posted: 0, rows_need_ledger: 0, rows_ready_to_post: 0, cut_short: [{ limit: 150, from: '2025-06-01', to: '2025-06-30' }] },
}

async function choose(...names: string[]) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(clientDetail('c1').queryKey, { id: 'c1', name: 'Laxmi' } as never)
  const root = createRootRoute({ component: () => <UploadProvider clientId="c1">{null}</UploadProvider> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory({ initialEntries: ['/'] }) })
  render(<QueryClientProvider client={queryClient}><RouterProvider router={router} /></QueryClientProvider>)
  await waitFor(() => {
    act(() => void document.dispatchEvent(new Event('autoca:upload')))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
  fireEvent.change(await screen.findByLabelText('Choose statements'), { target: { files: names.map((n) => new File(['x'], n)) } })
  fireEvent.click(await screen.findByRole('button', { name: /Upload and read/ }))
}

beforeEach(() => post.mockReset())

it('lists each thing wrong with the file instead of one paragraph, and takes an old .xls', async () => {
  post.mockResolvedValue(failed)
  await choose('joined.xls')
  expect(await screen.findByText(REPEATED)).toBeInTheDocument()
  expect(screen.getByText(GAP)).toBeInTheDocument()
  expect(screen.getByText(/Some transactions are in this file twice, or missing from it/)).toBeInTheDocument()
  expect(screen.queryByText('one long paragraph')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Show me how it was read' })).toBeNull()
})

it('says the first problem on the file’s own line in a batch, and that there are more', async () => {
  post.mockResolvedValue(failed)
  await choose('a.pdf', 'b.pdf')
  expect(await screen.findAllByText(/3 transactions on 15-04-2025.*And 1 more/)).toHaveLength(2)
})

it('warns when a statement that was read had been cut short by the bank', async () => {
  post.mockResolvedValue(cut)
  await choose('june.pdf')
  expect(await screen.findByText(/stopped this statement for 01-06-2025 to 30-06-2025 at 150 entries/)).toBeInTheDocument()
})

it('lists every statement a joined file held, the period still missing and any part not read', async () => {
  const stretch = (id: string, a: string, b: string, rows: number) => ({ id, bank_account: 'b1', bank_account_label: 'Test Bank A/c 0001', period_start: a, period_end: b, rows, opening_balance_display: '₹1.00', closing_balance_display: '₹2.00' })
  post.mockResolvedValue({
    ...cut,
    result: {
      ...cut.result, cut_short: [], repeated_in_file: 14,
      statements: [stretch('s1', '2025-04-01', '2025-05-31', 100), stretch('s2', '2025-07-01', '2025-07-31', 48)],
      unread_parts: [{ pages: [19, 24], period: ['2025-08-01', '2025-08-31'], message: 'Row 3 does not add up.' }],
      missing_periods: [{ after: '2025-05-31', before: '2025-07-01', from_display: '₹2.00', to_display: '₹1.00', movement_display: '-₹1.00' }],
    },
  })
  await choose('joined.pdf')
  expect(await screen.findByText(/This file holds several statements/)).toBeInTheDocument()
  expect(screen.getByText('01-07-2025 to 31-07-2025')).toBeInTheDocument()
  expect(screen.getByText(/Missing: 01-06-2025 to 30-06-2025/)).toBeInTheDocument()
  expect(screen.getByText(/Pages 19 to 24 \(01-08-2025 to 31-08-2025\): Row 3 does not add up\./)).toBeInTheDocument()
})
