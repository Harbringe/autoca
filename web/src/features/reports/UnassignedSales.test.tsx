import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { Gstr1 } from '@/api/queries/books'
import { UnassignedSales } from './UnassignedSales'

vi.mock('@/api/client', () => ({ raw: { put: vi.fn().mockResolvedValue(undefined) } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

it('puts the ticked sales under the chosen GSTIN', async () => {
  const bill = (n: string) => ({ bill: n, number: n, date: '2025-10-05', party: 'Mehta', value_paise: 100, kind: 'SALES' })
  const data = { unassigned_bills: [bill('A-1'), bill('A-2')], registrations: [{ id: 'mh', gstin: '27X' }, { id: 'ka', gstin: '29X' }] } as unknown as Gstr1
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UnassignedSales clientId="c1" data={data} />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('checkbox', { name: /A-2/ }))
  expect(screen.getByRole('button', { name: 'Put 1 under this GSTIN' })).toBeDisabled()
  await userEvent.selectOptions(screen.getByLabelText('GSTIN for these sales'), 'ka')
  await userEvent.click(screen.getByRole('button', { name: 'Put 1 under this GSTIN' }))
  await waitFor(() => expect(raw.put).toHaveBeenCalledWith('/api/v1/clients/c1/reports/bills-gstin/', { bills: ['A-1'], registration: 'ka' }))
})
