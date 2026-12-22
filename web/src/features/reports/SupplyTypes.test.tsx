import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { Gstr1 } from '@/api/queries/books'
import { GstAdvances } from './GstAdvances'
import { SupplyTypes } from './SupplyTypes'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

const sale = (bill: string, number: string) => ({ bill, number, date: '2025-10-05', party: 'Walk In', value_paise: 500000, told: false, supply_type: '', ecommerce: '', note: '', buyer_rate: null })
const ROWS = {
  rows: [sale('b1', 'E-1'), sale('b2', 'E-2')], total: 2, untold: 2,
  supply_types: [{ code: '', name: 'Ordinary sale' }, { code: 'EXPORT_UNPAID', name: 'Export without payment of tax' }, { code: 'EXEMPT', name: 'Exempt' }],
  ecommerce_roles: [{ code: '', name: 'Not through an operator' }, { code: 'TCS', name: 'Operator collects tax at source' }],
}
const wrap = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>)

beforeEach(() => vi.clearAllMocks())

describe('SupplyTypes', () => {
  it('says the kind of several sales at once, sending only what was changed', async () => {
    vi.mocked(raw.get).mockResolvedValue(ROWS)
    wrap(<SupplyTypes clientId="c1" month="2025-10" registration="" data={{} as Gstr1} />)
    expect(await screen.findByText(/2 sales without GST/)).toBeInTheDocument()
    expect(screen.getAllByText('Not said')).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: 'Choose all shown' }))
    await userEvent.click(screen.getByRole('button', { name: 'Say what they are' }))
    await userEvent.selectOptions(screen.getByLabelText('Kind of supply'), 'EXEMPT')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(raw.put).toHaveBeenCalledWith('/api/v1/clients/c1/reports/gstr1/supply-types/', { bills: ['b1', 'b2'], supply_type: 'EXEMPT' }))
  })

  it('asks an export for its shipping bill, and shows why the server refused', async () => {
    vi.mocked(raw.get).mockResolvedValue(ROWS)
    vi.mocked(raw.put).mockRejectedValue(new Error('refused'))
    wrap(<SupplyTypes clientId="c1" month="2025-10" registration="r1" data={{} as Gstr1} />)
    await userEvent.click(await screen.findByLabelText('Choose E-1'))
    await userEvent.click(screen.getByRole('button', { name: 'Say what it is' }))
    expect(screen.queryByLabelText('Port code')).not.toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Kind of supply'), 'EXPORT_UNPAID')
    await userEvent.type(screen.getByLabelText('Port code'), 'innsa1')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(raw.put).toHaveBeenCalledWith(expect.any(String), { bills: ['b1'], supply_type: 'EXPORT_UNPAID', port_code: 'INNSA1' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })
})

describe('GstAdvances', () => {
  it('enters an advance in paise and removes one', async () => {
    const row = { id: 'a1', month: '2025-10', kind: 'RECEIVED', place_of_supply: '27', rate: '18.00', amount_paise: 1000000, tax_paise: 180000, corrects: null, note: '' }
    vi.mocked(raw.get).mockResolvedValue({ covers: ['2025-10'], rows: [row], unapplied: [{ party: 'Mehta Stores', date: '2025-10-03', amount_paise: 500000 }] })
    vi.mocked(raw.post).mockResolvedValue({})
    wrap(<GstAdvances clientId="c1" registration="r1" month="2025-10" states={[{ code: '27', name: 'Maharashtra' }]} />)
    expect(await screen.findByText(/Mehta Stores/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Enter an advance' }))
    await userEvent.selectOptions(screen.getByLabelText('State of the advance'), '27')
    await userEvent.type(screen.getByLabelText('Amount without tax'), '2500.50')
    await userEvent.click(screen.getByRole('button', { name: 'Save the advance' }))
    const at = '/api/v1/clients/c1/gst/registrations/r1/advances/'
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith(at, { month: '2025-10', kind: 'RECEIVED', place_of_supply: '27', rate: '18', amount_paise: 250050, corrects: null, note: '' }))
    await userEvent.click(screen.getByRole('button', { name: /Remove the advance/ }))
    await waitFor(() => expect(raw.delete).toHaveBeenCalledWith(`${at}a1/`))
  })
})
