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

function open(buyer: PartyFacts, over: Partial<VoucherPrefill> = {}, onFile: Party[] = [PARTY]) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(billsQuery(CLIENT).queryKey, [])
  queryClient.setQueryData(partiesQuery(CLIENT).queryKey, onFile)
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

describe('Saving a new party from the bill', () => {
  const post = vi.spyOn(raw, 'post')
  beforeEach(() => {
    post.mockReset()
    vi.stubGlobal('fetch', () => new Promise(() => {})) // the lists refresh behind the form
    return () => vi.unstubAllGlobals()
  })

  it('puts the customer on file on its own, without saving the bill', async () => {
    post.mockResolvedValue({ id: 'p9', canonical_name: 'Namuna Kirana', role: 'CUSTOMER', is_active: true, gstin: '', ledger: null })
    open({ name: 'Namuna Kirana', gstin: '' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save customer' }))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith(expect.stringContaining('/parties/'), expect.objectContaining({ canonical_name: 'Namuna Kirana', role: 'CUSTOMER' }))
    expect(screen.queryByRole('button', { name: 'Save customer' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Customer')).toHaveValue('p9')
    expect(screen.getByText(/is already on file/)).toBeInTheDocument()
  })

  it('keeps the TDS section chosen on a sale for the customer, and books the whole bill', async () => {
    const patch = vi.spyOn(raw, 'patch').mockResolvedValue({ ...PARTY, tds_section: '194C' })
    post.mockRejectedValue(new Error('stop here'))
    open({ name: 'Vimal Kirana', gstin: '' }, { partyId: 'p1', newParty: undefined })
    await userEvent.click(await screen.findByRole('button', { name: 'Add TDS' }))
    await userEvent.selectOptions(screen.getByLabelText('TDS section'), '194C')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await vi.waitFor(() => expect(patch).toHaveBeenCalledWith(expect.stringContaining('/parties/p1/'), expect.objectContaining({ tds_section: '194C' })))
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith(expect.stringContaining('/bills/'), expect.objectContaining({ tds_section: '' })))
  })

  it('asks for the name, and for purchase or sale, before it can', async () => {
    open({ name: '', gstin: '' }, { kindUnsure: true } as Partial<VoucherPrefill>)
    await userEvent.click(await screen.findByRole('button', { name: /^Save (customer|supplier)$/ }))
    expect(screen.getByText('Say whether this is a purchase or a sale.')).toBeInTheDocument()
    expect(post).not.toHaveBeenCalled()
  })
})

describe('A sale that charges freight', () => {
  it('puts the freight into the value with one click, so the total is the bill’s', async () => {
    open({ name: 'Vimal Kirana', gstin: '' }, { partyId: 'p1', newParty: undefined, charges: { freight: 20_000, tcs: 1_000 } })
    const totals = await screen.findByRole('region', { name: 'What this comes to' })
    expect(totals).toHaveTextContent('₹1,050.00')
    expect(screen.getByRole('list', { name: 'To check' })).toHaveTextContent('₹10.00 of TCS')
    await userEvent.click(screen.getByRole('button', { name: 'Add to the value' }))
    expect(totals).toHaveTextContent('₹1,250.00')
    expect(screen.queryByRole('button', { name: 'Add to the value' })).not.toBeInTheDocument()
  })
})

describe('A sale to somebody on file as a supplier', () => {
  it('offers to make them a customer too, instead of a second party', async () => {
    const supplier = { ...PARTY, id: 'p2', canonical_name: 'Ravi Traders', role: 'VENDOR', version: 1 } as unknown as Party
    const patch = vi.spyOn(raw, 'patch').mockResolvedValue({ ...supplier, role: 'BOTH', version: 2 })
    open({ name: 'Ravi Traders', gstin: '' }, {}, [PARTY, supplier])
    const offer = await screen.findByRole('button', { name: 'Make them a customer too' })
    expect(screen.queryByRole('button', { name: 'Save customer' })).not.toBeInTheDocument()
    await userEvent.click(offer)
    expect(patch).toHaveBeenCalledWith(expect.stringContaining('/parties/p2/'), { role: 'BOTH', expected_version: 1 })
    expect(await screen.findByText('Ravi Traders is now both a supplier and a customer.')).toBeInTheDocument()
    expect(screen.getByLabelText('Customer')).toHaveValue('p2')
    patch.mockRestore()
  })
})
