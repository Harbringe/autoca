import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { GstTieOutReport } from './GstTieOutReport'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn() } }))
vi.mock('./Gstr3bWorking', () => ({ Gstr3bWorking: () => <p>the 3B</p> }))
vi.mock('./Gstr1Working', () => ({ Gstr1Working: () => null }))

function show(body: object, registrations: object[] = []) {
  vi.mocked(raw.get).mockImplementation((url: string) => Promise.resolve(url.includes('registrations') ? { results: registrations, next: null } : body) as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <GstTieOutReport clientId="c1" fy={2025} />
    </QueryClientProvider>,
  )
}

describe('GstTieOutReport', () => {
  it('shows each head and says where the books differ', async () => {
    show({
      fy: 2025,
      agrees: false,
      heads: [{ side: 'input', head: 'CGST', invoices_paise: 900000, books_paise: 1000000, difference_paise: 100000 }],
      months: [{ month: '2025-10', outward_taxable_paise: 0, inward_taxable_paise: 10000000, input_cgst_paise: 900000 }],
      net: { output_paise: 0, input_paise: 900000, payable_paise: -900000 },
    })
    expect(await screen.findByText(/do not carry what the invoices say/)).toBeInTheDocument()
    expect(screen.getByText('Input CGST')).toBeInTheDocument()
    expect(screen.getByText('Oct')).toBeInTheDocument()
    expect(screen.getByText('Carried forward as credit')).toBeInTheDocument()
  })

  it('says so when there is nothing yet', async () => {
    show({ fy: 2025, agrees: true, heads: [], months: [], net: { output_paise: 0, input_paise: 0, payable_paise: 0 } })
    expect(await screen.findByText(/No sales or purchase invoices/)).toBeInTheDocument()
    expect(screen.queryByText('the 3B')).not.toBeInTheDocument()
  })

  it('keeps the returns for a registered client with nothing booked, who files nil returns', async () => {
    show({ fy: 2025, agrees: true, heads: [], months: [], net: { output_paise: 0, input_paise: 0, payable_paise: 0 } }, [{ id: 'r1', gstin: '27AAAPL1234C1Z5' }])
    expect(await screen.findByText('the 3B')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open the GSTR-9' })).toBeInTheDocument()
  })
})
