import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { bills as billsQuery } from '@/api/queries/bills'
import { ledgers as ledgersQuery, parties as partiesQuery } from '@/api/queries/books'
import { clientDetail } from '@/api/queries/clients'
import type { Client, LedgerAccount, Party } from '@/api/types'
import { VoucherForm, type PartyFacts, type VoucherPrefill } from './VoucherForm'

vi.mock('@/session/session', () => ({
  useSession: () => ({ me: { permissions: ['journal.approve', 'journal.view'] }, can: () => true }),
}))
vi.mock('@/features/shell/useFy', () => ({ useFy: () => ({ fy: 2026 }) }))

const CLIENT = 'c1'
const PARTY = { id: 'p1', canonical_name: 'Vimal Kirana', role: 'CUSTOMER', is_active: true, gstin: '', ledger: null } as unknown as Party
const SALES = { id: 'l1', name: 'Sales', group: 'SALES', status: 'ACTIVE', is_active: true } as unknown as LedgerAccount

function open(buyer: PartyFacts, over: Partial<VoucherPrefill> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(billsQuery(CLIENT).queryKey, [])
  queryClient.setQueryData(partiesQuery(CLIENT).queryKey, [PARTY])
  queryClient.setQueryData(ledgersQuery(CLIENT).queryKey, [SALES])
  queryClient.setQueryData(clientDetail(CLIENT).queryKey, { id: CLIENT, name: 'Acme', can_post: true } as unknown as Client)
  const prefill: VoucherPrefill = {
    kind: 'SALES', reference: '7', billDate: '2026-11-07', taxablePaise: 100_000, cgstPaise: 2500, sgstPaise: 2500, igstPaise: 0, cessPaise: 0, roundOffPaise: 0,
    headLedger: 'l1', document: 'd1', newParty: { name: buyer.name, gstin: '' }, facts: { buyer }, ...over,
  }
  render(
    <QueryClientProvider client={queryClient}>
      <VoucherForm clientId={CLIENT} formId="f" onClose={() => {}} prefill={prefill} />
      <button type="submit" form="f">Save</button>
    </QueryClientProvider>,
  )
}

describe('A new name read from handwriting', () => {
  const post = vi.spyOn(raw, 'post')
  beforeEach(() => {
    post.mockReset()
    post.mockRejectedValue(new Error('stop here'))
  })

  it('is added only once somebody has compared it with the bill', async () => {
    open({ name: 'Namuna Kirana', gstin: '', original: 'नमुना किराणा' })
    expect(await screen.findByRole('img', { name: /where the name is written/ })).toHaveAttribute('src', expect.stringContaining('/documents/d1/preview/1/'))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Compare the name with the bill')
    expect(post).not.toHaveBeenCalled()

    await userEvent.clear(screen.getByLabelText('Name'))
    await userEvent.type(screen.getByLabelText('Name'), 'Namune Kirana')
    await userEvent.click(screen.getByRole('checkbox', { name: '“Namune Kirana” is the name on the bill' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(post).toHaveBeenCalledWith(expect.stringContaining('/parties/'), expect.objectContaining({ canonical_name: 'Namune Kirana' }))
  })

  it('corrects the misread name everywhere once confirmed, and asks again when it is changed', async () => {
    open({ name: 'Namuna Kirana', gstin: '', original: 'नमुना किराणा' }, { reference: 'CS-071126-NAMUNA', narration: 'Being sale of oil to Namuna Kirana', details: { buyer_name: 'Namuna Kirana' } })
    const name = await screen.findByLabelText('Name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Vasant Kirana')
    await userEvent.click(screen.getByRole('checkbox', { name: /is the name on the bill/ }))
    expect(screen.getByLabelText('Bill no.')).toHaveValue('CS-071126-VASANT')
    expect(screen.getByLabelText('Name on the bill')).toHaveValue('Vasant Kirana')
    await userEvent.click(screen.getByRole('tab', { name: 'Books' }))
    expect(screen.getByDisplayValue('Being sale of oil to Vasant Kirana')).toBeInTheDocument()
    await userEvent.type(name, 's')
    expect(screen.getByRole('checkbox', { name: /is the name on the bill/ })).not.toBeChecked()
  })

  it('is asked about when written by hand in English letters too', async () => {
    open({ name: 'Namuna Stores', gstin: '' }, { facts: { buyer: { name: 'Namuna Stores', gstin: '' }, handwritten: true } })
    expect(await screen.findByRole('group', { name: 'Check the name' })).toBeInTheDocument()
  })

  it('is not asked about for a printed name', async () => {
    open({ name: 'Namuna Stores', gstin: '' })
    expect(await screen.findByLabelText('Name')).toHaveValue('Namuna Stores')
    expect(screen.queryByRole('group', { name: 'Check the name' })).not.toBeInTheDocument()
  })

  it('is not asked about for a customer already on file', async () => {
    open({ name: 'Vimal Kirana', gstin: '', original: 'विमल किराणा' }, { partyId: 'p1', newParty: undefined })
    expect(await screen.findByText(/is already on file/)).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Check the name' })).not.toBeInTheDocument()
  })
})
