import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { BankAccount } from '@/api/types'
import { OpeningBalance } from './UploadDialog'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

const account = { id: 'a1', label: 'Main Bank', opening_balance_paise: null, opening_as_of: null, has_opening_balance: false, opening_basis: '' } as unknown as BankAccount
const show = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <OpeningBalance clientId="c1" account={account} onDone={() => {}} />
    </QueryClientProvider>,
  )

beforeEach(() => vi.mocked(raw.get).mockReset())

it('fills the form with the suggested opening and explains it', async () => {
  vi.mocked(raw.get).mockResolvedValue({ opening_balance_paise: 2418943, opening_balance_display: '₹24,189.43', opening_as_of: '2025-04-01', basis: 'STATEMENT', check: { message: 'Filled in from the statement.' } })
  show()
  await waitFor(() => expect(screen.getByLabelText('Opening balance (₹)')).toHaveValue('24189.43'))
  expect(screen.getByLabelText('As at')).toHaveValue('01-04-2025')
  expect(screen.getByText('Filled in from the statement.')).toBeInTheDocument()
})

it('never overwrites what a person has begun to type', async () => {
  let answer: (v: unknown) => void = () => {}
  vi.mocked(raw.get).mockReturnValue(new Promise((r) => (answer = r)))
  show()
  await userEvent.type(screen.getByLabelText('Opening balance (₹)'), '5')
  answer({ opening_balance_paise: 2418943, opening_as_of: '2025-04-01', basis: 'STATEMENT', check: { message: 'Arrived.' } })
  await screen.findByText('Arrived.')
  expect(screen.getByLabelText('Opening balance (₹)')).toHaveValue('5')
})

it('says what would fill it in when nothing is known', async () => {
  vi.mocked(raw.get).mockResolvedValue({ opening_balance_paise: null, opening_as_of: null, basis: '', check: null })
  show()
  expect(await screen.findByText(/Nothing to go on yet/)).toBeInTheDocument()
})
