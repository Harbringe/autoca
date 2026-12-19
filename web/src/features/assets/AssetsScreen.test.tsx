import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { assetSchedule, tdsSummary } from '@/api/queries/bills'
import { clientDetail } from '@/api/queries/clients'
import type { AssetSchedule, Client, TdsSummary } from '@/api/types'
import { TdsScreen } from '@/features/tds/TdsScreen'
import { AssetsScreen } from './AssetsScreen'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(() => new Promise(() => {})), post: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ me: { permissions: [] }, can: () => true }) }))
vi.mock('@/features/shell/useFy', () => ({ useFy: () => ({ fy: 2025 }) }))

function show(ui: React.ReactElement, seed: (client: QueryClient) => void) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(clientDetail('c1').queryKey, { id: 'c1', name: 'Acme', can_post: true } as unknown as Client)
  seed(queryClient)
  render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

it('lists each asset with its terms and figures, and totals what it shows', async () => {
  const asset = (id: string, name: string, method: string) => ({ id, name, method, method_display: method, life_years: 8, rate_bp: 1500, ledger_name: 'Plant', put_to_use: '2025-06-01', disposed_on: null })
  const rows = [
    { asset: asset('a1', 'Lathe', 'WDV'), days_in_use: 304, opening_paise: 10_000_000, depreciation_paise: 1_250_000, closing_paise: 8_750_000 },
    { asset: asset('a2', 'Van', 'SLM'), days_in_use: 365, opening_paise: 5_000_000, depreciation_paise: 500_000, closing_paise: 4_500_000 },
  ]
  show(<AssetsScreen clientId="c1" />, (q) => q.setQueryData(assetSchedule('c1', 2025).queryKey, { rows, total_depreciation_display: '', total_closing_display: '' } as unknown as AssetSchedule))
  const table = await screen.findByRole('table', { name: 'Depreciation for FY 2025-26' })
  const van = within(within(table).getByRole('row', { name: /Van/ }))
  expect(van.getByText('8 years')).toBeInTheDocument()
  expect(van.getByText('01-06-2025')).toBeInTheDocument()
  expect(van.getByRole('button', { name: 'Sold' })).toBeInTheDocument()
  expect(within(table).getByText('17,500.00')).toBeInTheDocument()
})

it('lists TDS by section and month, says what is late, and totals it', async () => {
  const month = (section: string, m: number, unpaid: number, overdue: boolean) => ({
    section, year: 2025, month: m, quarter: 1, financial_year: 2025, due: '2025-07-07', overdue, deducted_paise: 100_000, deposited_paise: 100_000 - unpaid, unpaid_paise: unpaid,
  })
  show(<TdsScreen clientId="c1" />, (q) => q.setQueryData(tdsSummary('c1').queryKey, { months: [month('194C', 5, 0, false), month('194J', 6, 40_000, true)], payments_without_challan: [] } as unknown as TdsSummary))
  const table = await screen.findByRole('table', { name: 'TDS by section and month' })
  expect(within(within(table).getByRole('row', { name: /194J/ })).getByText('Late')).toBeInTheDocument()
  expect(within(table).getByText('2,000.00')).toBeInTheDocument()
})
