import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { GstRegistration } from '@/api/types'
import { EInvoicing } from './EInvoicing'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

const at = '/api/v1/clients/c1/gst/registrations/r1/'
function show(enabled: boolean) {
  vi.mocked(raw.get).mockImplementation((url: string) =>
    Promise.resolve(url.includes('consolidated') ? { can_go: [], made: [] } : { enabled, logins: { EINVOICE: false, EWAYBILL: true } }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <EInvoicing clientId="c1" registrations={[{ id: 'r1', gstin: '27AAAAA0000A1Z5' } as GstRegistration]} />
    </QueryClientProvider>,
  )
}

beforeEach(() => vi.clearAllMocks())

describe('EInvoicing', () => {
  it('saves a login and clears it from the screen', async () => {
    show(true)
    vi.mocked(raw.post).mockResolvedValue({ enabled: true, logins: { EINVOICE: true, EWAYBILL: true } })
    await userEvent.click(await screen.findByRole('button', { name: 'Add' }))
    await userEvent.type(screen.getByLabelText('API username'), 'API_demo')
    await userEvent.type(screen.getByLabelText('API password'), 'made-up')
    await userEvent.click(screen.getByRole('button', { name: 'Try it and save' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith(`${at}nic-logins/`, { service: 'EINVOICE', username: 'API_demo', password: 'made-up' }))
    await waitFor(() => expect(screen.queryByLabelText('API password')).not.toBeInTheDocument())
    expect(screen.getAllByText('Saved')).toHaveLength(2)
  })

  it('asks for no login where the server makes none, and still looks up an IRN', async () => {
    show(false)
    expect(await screen.findByText(/not switched on for this server/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add' })).not.toBeInTheDocument()
    vi.mocked(raw.post).mockResolvedValue({
      sold: false, number: 'P-9', date: '05/10/2025', party: 'Ravi Traders', gstin: '24AAACS1234A1Z1', total_paise: 1180000, status: 'active', bill: null, agrees: false,
    })
    const irn = 'ab'.repeat(32)
    await userEvent.type(screen.getByLabelText(/IRN to look up/), irn)
    await userEvent.click(screen.getByRole('button', { name: 'Look up' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith(`${at}e-invoice/`, { irn }))
    expect(await screen.findByText(/It is not in the books/)).toBeInTheDocument()
  })

  it('puts several e-way bills on one after asking again, and changes its vehicle', async () => {
    const trip = { id: 't1', number: '2210011690', made_at: '2025-10-05T10:00:00Z', eways: ['181010000001', '181010000002'], vehicle_no: 'MH12AB1234', place: 'Pune', replaced_by: '' }
    const can_go = [{ ewb_no: '181010000001', reference: 'B-1', party: 'Mehta Stores', total_paise: 5900000, valid_until: null }]
    show(true)
    vi.mocked(raw.get).mockImplementation((url: string) => Promise.resolve(url.includes('consolidated') ? { can_go, made: [] } : { enabled: true, logins: { EINVOICE: false, EWAYBILL: true } }))
    await userEvent.click(await screen.findByRole('button', { name: 'Open' }))
    await userEvent.click(screen.getByLabelText(/181010000001/))
    await userEvent.type(screen.getByLabelText('Vehicle number'), 'MH12AB1234')
    await userEvent.type(screen.getByLabelText('Sets out from'), 'Pune')
    await userEvent.type(screen.getByLabelText('State code there'), '27')
    expect(screen.getByRole('button', { name: 'Put them on one' })).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Other e-way bill numbers'), '181010000002')
    await userEvent.click(screen.getByRole('button', { name: 'Put them on one' }))
    expect(raw.post).not.toHaveBeenCalled()
    vi.mocked(raw.post).mockResolvedValue({ can_go, made: [trip] })
    await userEvent.click(screen.getByRole('button', { name: 'Make it' }))
    expect(raw.post).toHaveBeenCalledWith(`${at}consolidated-eways/`, { mode: 'ROAD', place: 'Pune', state: '27', vehicle_no: 'MH12AB1234', eways: ['181010000001', '181010000002'] })
    await userEvent.click(await screen.findByRole('button', { name: 'Change the vehicle' }))
    expect(screen.getByRole('button', { name: 'Change it' })).toBeDisabled()
  })
})
