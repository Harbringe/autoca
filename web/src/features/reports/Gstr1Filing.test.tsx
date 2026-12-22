import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import type { Gstr1 } from '@/api/queries/books'
import { Gstr1Filing } from './Gstr1Filing'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))
vi.mock('@tanstack/react-router', () => ({ Link: ({ children }: { children: React.ReactNode }) => children }))
vi.mock('@/features/gst/PortalConnection', () => ({ PortalConnection: () => null }))

const GSTIN = '27AAAAA0000A1Z5'
const data = (blocking: string[] = []) => ({ registration: { id: 'r1', gstin: GSTIN }, checks: { blocking, warnings: [] } }) as unknown as Gstr1
const state = (over: object) => ({ enabled: true, status: '', uploaded_at: null, filed_at: null, ack_num: '', file: null, is_nil: false, nil_possible: false, books_changed: false, ...over })

function show(d: Gstr1) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Gstr1Filing clientId="c1" month="2025-10" data={d} />
    </QueryClientProvider>,
  )
}

describe('Gstr1Filing', () => {
  it('will not upload while something blocks it', async () => {
    vi.mocked(raw.get).mockResolvedValue(state({}))
    show(data(['B-9: an invoice number is too long.']))
    expect(await screen.findByRole('button', { name: 'Upload to the portal' })).toBeDisabled()
    expect(screen.getByText('B-9: an invoice number is too long.')).toBeInTheDocument()
  })

  it('files only once the GSTIN is typed again', async () => {
    vi.mocked(raw.get).mockResolvedValue(state({ status: 'PROCEEDED' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'FILED', ack_num: 'AA1' }))
    show(data())
    await userEvent.type(await screen.findByLabelText("Signatory's PAN"), 'abcde1234f')
    await userEvent.type(screen.getByLabelText('Filing OTP'), '123456')
    const file = screen.getByRole('button', { name: 'File GSTR-1' })
    expect(file).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Type the GSTIN to confirm'), GSTIN)
    await userEvent.click(file)
    await waitFor(() =>
      expect(raw.post).toHaveBeenCalledWith('/api/v1/clients/c1/gst/registrations/r1/gstr1/2025-10/file/', { pan: 'ABCDE1234F', otp: '123456', gstin: GSTIN }),
    )
  })

  it('warns when the books have changed since the return was filed', async () => {
    vi.mocked(raw.get).mockResolvedValue(state({ status: 'FILED', ack_num: 'AA1', books_changed: true }))
    show(data())
    expect(await screen.findByText(/changed since this was filed/)).toBeInTheDocument()
  })

  it('sends a Tally file instead of the books, and shows where the two disagree', async () => {
    const file = { filename: 'GSTR1.json', added_at: '2025-11-02T10:00:00Z', sales: 2, books_empty: false, differences: ['Invoice B-2: in the file but not in the books.'], extra_tables: ['Exports'] }
    vi.mocked(raw.get).mockResolvedValue(state({}))
    vi.mocked(raw.post).mockResolvedValue(state({ file }))
    show(data(['2 sales have no state.']))
    expect(await screen.findByRole('button', { name: 'Upload to the portal' })).toBeDisabled()
    vi.mocked(raw.get).mockResolvedValue(state({ file }))
    await userEvent.upload(screen.getByLabelText('GSTR-1 JSON from Tally'), new File(['{}'], 'GSTR1.json', { type: 'application/json' }))
    expect(await screen.findByText(/B-2: in the file but not in the books/)).toBeInTheDocument()
    expect(vi.mocked(raw.post).mock.calls.at(-1)?.[0]).toContain('/gstr1/2025-10/source/')
    expect(screen.queryByText('2 sales have no state.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Upload to the portal' })).toBeEnabled()
  })

  it('offers a nil return when there is nothing to report', async () => {
    vi.mocked(raw.get).mockResolvedValue(state({ nil_possible: true }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'PROCEEDED', is_nil: true, nil_possible: true }))
    show(data())
    await userEvent.click(await screen.findByRole('button', { name: 'Prepare a nil return' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith('/api/v1/clients/c1/gst/registrations/r1/gstr1/2025-10/nil/', {}))
    expect(screen.queryByRole('button', { name: 'Upload to the portal' })).toBeNull()
  })

  it("asks again before clearing the portal's copy, and shows table 12 and 13 differences apart", async () => {
    vi.mocked(raw.get).mockResolvedValue(state({ status: 'UPLOADED' }))
    vi.mocked(raw.post).mockResolvedValue(state({ status: 'UPLOADED', portal_state: 'processed', differences: [], notes: ['HSN 1507 at 5%: the portal has 0, the books 10.'] }))
    show(data())
    await userEvent.click(await screen.findByRole('button', { name: 'Compare with the books' }))
    expect(await screen.findByText(/do not stop it/)).toBeInTheDocument()
    vi.mocked(raw.post).mockClear()
    await userEvent.click(screen.getByRole('button', { name: "Clear the portal's copy" }))
    expect(raw.post).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Clear it' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith('/api/v1/clients/c1/gst/registrations/r1/gstr1/2025-10/clear/', {}))
  })

  it('says so when the server does not send returns to the portal', async () => {
    vi.mocked(raw.get).mockResolvedValue(state({ enabled: false }))
    show(data())
    expect(await screen.findByText(/not switched on/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Upload to the portal' })).toBeNull()
  })
})
