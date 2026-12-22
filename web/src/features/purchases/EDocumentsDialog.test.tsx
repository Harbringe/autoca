import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { EDocumentsDialog } from './EDocumentsDialog'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))
const saveFile = vi.fn()
vi.mock('@/platform/download', () => ({ saveFile: (...a: unknown[]) => saveFile(...a) }))

const DRAFT = {
  eligible: true,
  note: 'E-invoicing applies to a taxpayer whose aggregate turnover has been over Rs 5 crore.',
  e_invoice: { json: { Version: '1.1' }, missing: ["Mehta Stores's address and pincode."] },
  eway_bill: { json: { version: '1.0.0621' }, missing: ['The distance in km.'], required: true },
}

const STATE = {
  enabled: false, can_issue: true, can_travel: true, going: 'to_customer', registration: 'r1', logins: { EINVOICE: true, EWAYBILL: false }, irn: '', irn_ack_no: '', irn_at: null, irn_cancelled_at: null,
  irn_cancellable: false, ewb_no: '', ewb_at: null, ewb_valid_until: null, ewb_cancelled_at: null, ewb_cancellable: false, details: {},
}

function show(body: object = DRAFT, state: object = STATE) {
  vi.mocked(raw.get).mockResolvedValue(state)
  vi.mocked(raw.post).mockResolvedValue(body)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EDocumentsDialog clientId="c1" billId="b1" reference="S-1" onClose={() => undefined} />
    </QueryClientProvider>,
  )
}

beforeEach(() => vi.clearAllMocks())

describe('EDocumentsDialog', () => {
  it('lists what is missing, refreshes with the details given, and downloads each file', async () => {
    show()
    expect(await screen.findByText("Mehta Stores's address and pincode.")).toBeInTheDocument()
    expect(screen.getByText('needed: the invoice is over ₹50,000')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Buyer pincode'), '400001')
    await userEvent.type(screen.getByLabelText('Distance (km)'), '150')
    await userEvent.click(screen.getByRole('button', { name: 'Update the draft' }))
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith('/api/v1/clients/c1/bills/b1/e-documents/', { buyer_pin: '400001', distance_km: 150 }))
    await userEvent.click(screen.getByRole('button', { name: 'Download E-invoice JSON' }))
    await waitFor(() => expect(saveFile).toHaveBeenCalledWith('e-invoice-S-1.json', expect.any(Blob)))
  })

  it('registers the invoice only after a second click, with what was given before for this buyer', async () => {
    const ready = { ...DRAFT, e_invoice: { json: {}, missing: [] } }
    show(ready, { ...STATE, enabled: true, details: { buyer_pin: '395002' } })
    await userEvent.click(await screen.findByRole('button', { name: 'Register the e-invoice' }))
    expect(raw.post).not.toHaveBeenCalledWith(expect.stringContaining('/e-document/irn/'), expect.anything())
    vi.mocked(raw.post).mockResolvedValue({ ...STATE, enabled: true, irn: 'a'.repeat(64), irn_at: '2025-10-05T10:00:00Z', irn_cancellable: true })
    await userEvent.click(screen.getByRole('button', { name: 'Register it' }))
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith('/api/v1/clients/c1/bills/b1/e-document/irn/', { buyer_pin: '395002' }))
    expect(await screen.findByText(/Registered/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel the e-invoice' }))
    await userEvent.selectOptions(screen.getByLabelText('Reason'), '2')
    await userEvent.type(screen.getByLabelText('Remark'), 'Wrong rate')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel it' }))
    await waitFor(() => expect(raw.post).toHaveBeenLastCalledWith('/api/v1/clients/c1/bills/b1/e-document/irn/cancel/', { reason: '2', remark: 'Wrong rate' }))
  })

  it('moves and extends an e-way bill that is in force', async () => {
    show(DRAFT, { ...STATE, enabled: true, ewb_no: '171010000001', ewb_at: '2025-10-05T10:00:00Z', ewb_cancellable: true })
    expect(await screen.findByText(/171010000001/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Make the e-way bill' })).not.toBeInTheDocument()
    expect(screen.queryByText('The distance in km.')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Change the vehicle' }))
    await userEvent.type(screen.getByLabelText('New vehicle number'), 'mh12ab1234')
    await userEvent.type(screen.getByLabelText('Goods are now at'), 'Pune')
    await userEvent.type(screen.getByLabelText('State code there'), '27')
    await userEvent.selectOptions(screen.getByLabelText('Reason'), '1')
    await userEvent.type(screen.getByLabelText('Remark'), 'Breakdown')
    await userEvent.click(screen.getByRole('button', { name: 'Change it' }))
    await waitFor(() =>
      expect(raw.post).toHaveBeenLastCalledWith('/api/v1/clients/c1/bills/b1/e-document/eway/vehicle/', { vehicle_no: 'mh12ab1234', place: 'Pune', state: '27', reason: '1', remark: 'Breakdown' }),
    )
  })

  it('says so when the document is not one that needs an e-invoice', async () => {
    show({ eligible: false, note: 'E-invoices and e-way bills are for sales invoices, credit notes and debit notes.', e_invoice: null, eway_bill: null })
    expect(await screen.findByText(/are for sales invoices/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Download/ })).not.toBeInTheDocument()
  })

  it('makes an e-way bill for goods going back to a supplier, and no e-invoice', async () => {
    show({ ...DRAFT, e_invoice: null }, { ...STATE, enabled: true, can_issue: false, going: 'to_supplier', logins: { EINVOICE: true, EWAYBILL: true } })
    expect(await screen.findByText(/to the supplier’s/)).toBeInTheDocument()
    expect(screen.getByLabelText('Supplier pincode')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Register the e-invoice' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make the e-way bill' })).toBeEnabled()
  })

  it('needs the e-way bill login for goods coming back, even on a registered credit note', async () => {
    show(DRAFT, { ...STATE, enabled: true, going: 'from_customer', irn: 'a'.repeat(64) })
    expect(await screen.findByText(/from the buyer’s address to yours/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make the e-way bill' })).toBeDisabled()
  })
})
