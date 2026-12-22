import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { bill as billQuery, bills as billsQuery, invoiceReadings } from '@/api/queries/bills'
import { ledgers as ledgersQuery, parties as partiesQuery } from '@/api/queries/books'
import { clientDetail } from '@/api/queries/clients'
import type { Bill, BillDetail, Client, InvoiceReading, LedgerAccount, Party } from '@/api/types'
import { ExpensePage } from './ExpensePage'
import { prefillOfBill } from './prefill'

vi.mock('@/api/client', () => ({ raw: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/session/session', () => ({ useSession: () => ({ me: { permissions: [] }, can: () => true }) }))
const navigate = vi.fn()
/** What the page before left in the browser's history for this one. */
let historyState: object = {}
vi.mock('@tanstack/react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-router')>()),
  useNavigate: () => navigate,
  useRouterState: ({ select }: { select: (s: object) => unknown }) => select({ location: { state: historyState } }),
  Link: ({ children, ...rest }: { children: React.ReactNode }) => <a {...(rest as object)}>{children}</a>,
}))

const ledger = (id: string, name: string, group: string): LedgerAccount => ({ id, name, group, status: 'ACTIVE', is_active: true, is_bank_or_cash: false }) as unknown as LedgerAccount
const LEDGERS = [ledger('l1', 'Purchases', 'PURCHASE'), ledger('l2', 'Sales', 'SALES'), ledger('l3', 'Food & Beverages Expenses', 'INDIRECT_EXPENSE')]
const PARTIES = [{ id: 'p1', canonical_name: 'Jubilant FoodWorks Limited', role: 'VENDOR', is_active: true, gstin: '', ledger: null }] as unknown as Party[]

const READ = {
  supplier_name: 'Jubilant FoodWorks Limited',
  gstins: [],
  counterparty_gstin: '',
  invoice_no: '80154/26/O4160',
  invoice_date: '2026-09-27',
  taxable_paise: 100000,
  cgst_paise: 0,
  sgst_paise: 0,
  igst_paise: 0,
  cess_paise: 0,
  round_off_paise: 0,
  total_paise: 108300,
  total_display: '₹1,083.00',
  unsure: [],
  due_date: null,
  supplier_address: 'Silver Stone, Handewadi, Pune',
  supplier_pan: '',
  supplier_gstin: '27ABTPN5133F1ZF',
  buyer_gstin: '27AAACB2230M1ZT',
  buyer_name: 'Acme Traders',
  buyer_address: 'Mondha, Loha',
  place_of_supply: 'Maharashtra',
  payment_mode: 'card',
  payment_terms: '',
  currency: 'INR',
  expense_hint: 'Food and beverages',
  items: [
    { description: 'Biryani', hsn_sac: '9963', quantity: '2', unit: 'plate', rate_paise: 30000, amount_paise: 60000, gst_rate: 5 },
    { description: 'Thali', hsn_sac: '9963', quantity: '1', unit: '', rate_paise: 40000, amount_paise: 40000, gst_rate: 5 },
  ],
}

const READING = {
  id: 'r1',
  kind: 'PURCHASE',
  status: 'OPEN',
  document: 'd1',
  filename: 'lunch.jpeg',
  proved: true,
  unreadable_reason: '',
  attention: '',
  auto_booked: false,
  checks: [],
  created_at: '2026-10-05T10:00:00Z',
  suggested_party: { id: 'p1', name: 'Jubilant FoodWorks Limited' },
  matching_bill: null,
  bill: null,
  payments: [],
  read: READ,
} as unknown as InvoiceReading

function renderIt(props: Partial<React.ComponentProps<typeof ExpensePage>> = {}, readings: InvoiceReading[] = [READING], bills: Bill[] = [], detail?: BillDetail, client: object = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  queryClient.setQueryData(invoiceReadings('c1').queryKey, readings)
  queryClient.setQueryData(billsQuery('c1').queryKey, bills)
  queryClient.setQueryData(partiesQuery('c1').queryKey, PARTIES)
  queryClient.setQueryData(ledgersQuery('c1').queryKey, LEDGERS)
  queryClient.setQueryData(clientDetail('c1').queryKey, { id: 'c1', name: 'Acme', can_post: true, ...client } as unknown as Client)
  if (detail) queryClient.setQueryData(billQuery('c1', detail.id).queryKey, detail)
  render(
    <QueryClientProvider client={queryClient}>
      <ExpensePage clientId="c1" itemId="r1" as="reading" {...props} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  navigate.mockReset()
  historyState = {}
  vi.mocked(raw.post).mockReset()
  vi.mocked(raw.get).mockImplementation(async () => ({ pages: 1, filename: 'lunch.jpeg' }))
})

describe('one purchase or sale on its own page', () => {
  it('fills the form from the receipt and shows the receipt beside it', async () => {
    renderIt()

    expect(await screen.findByRole('heading', { name: /Purchase invoice · Jubilant FoodWorks Limited/ })).toBeInTheDocument()
    expect(screen.getByText('AI-assisted')).toBeInTheDocument()
    expect(screen.getByDisplayValue('80154/26/O4160')).toBeInTheDocument()
    expect(screen.getByDisplayValue('27-09-2026')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Supplier' })).toHaveValue('p1')
    // What else the bill prints, a page at a time: the party, how it was paid, and where it is booked.
    expect(screen.getByLabelText('Address')).toHaveValue('Silver Stone, Handewadi, Pune')
    await userEvent.click(screen.getByRole('tab', { name: 'Payment' }))
    expect(screen.getByLabelText('Paid by')).toHaveValue('card')
    await userEvent.click(screen.getByRole('tab', { name: 'Books' }))
    expect(screen.getByLabelText('Client’s GSTIN on this bill')).toHaveValue('27AAACB2230M1ZT')
    // The narration is worked out from the lines, the party and the invoice number.
    expect(screen.getByLabelText('Narration')).toHaveValue('Being purchase of Biryani, Thali from Jubilant FoodWorks Limited vide invoice 80154/26/O4160')
    expect(await screen.findByAltText('Page 1 of 1 of the uploaded file')).toBeInTheDocument()
    expect(screen.getByText('lunch.jpeg')).toBeInTheDocument()
  })

  it('points the taxable value at the ledger the receipt says it was for', async () => {
    renderIt()
    await userEvent.click(await screen.findByRole('tab', { name: 'Books' }))
    expect(await screen.findByPlaceholderText('Food & Beverages Expenses')).toBeInTheDocument()
  })

  it('lists the printed lines and offers one ledger line per item when they add up', async () => {
    renderIt()
    const lines = await screen.findByRole('table', { name: 'Lines on the bill' })
    expect(within(lines).getByDisplayValue('Biryani')).toBeInTheDocument()
    expect(within(lines).getAllByDisplayValue('9963')).toHaveLength(2)

    // each line is given a ledger of its own by the server, and the form puts it in
    vi.mocked(raw.post).mockResolvedValueOnce({
      ledgers: [
        { description: 'Biryani', ledger: 'l1', ledger_name: 'Purchases - Biryani', created: true },
        { description: 'Biryani', ledger: 'l1', ledger_name: 'Purchases - Biryani', created: false },
      ],
    } as never)
    await userEvent.click(screen.getByRole('tab', { name: 'Books' }))
    await userEvent.click(screen.getByRole('button', { name: 'Use one ledger per item' }))

    expect(await screen.findAllByRole('textbox', { name: 'Amount (₹)' })).toHaveLength(2)
    expect(screen.getByText('Biryani')).toBeInTheDocument()
  })

  it('lets a line be corrected, and offers the quantity this party usually sends', async () => {
    const withUsual = {
      ...READING,
      read: { ...READ, items: READ.items.map((i, n) => (n === 0 ? { ...i, quantity: '6', usual_quantity: '60', remembered: true, read_description: 'FPPUS 120 Bags' } : i)) },
    } as unknown as InvoiceReading
    renderIt({}, [withUsual])
    const description = await screen.findByLabelText('Item of line 1')
    await userEvent.clear(description)
    await userEvent.type(description, 'Cement PPC')
    expect(description).toHaveValue('Cement PPC')
    expect(screen.getByLabelText('Qty of line 1')).toHaveValue('6')
    await userEvent.click(screen.getByRole('button', { name: 'The rest of line 1' }))
    expect(screen.getByText('Read from the bill as: FPPUS 120 Bags')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Usually 60' }))
    expect(screen.getByLabelText('Qty of line 1')).toHaveValue('60')
  })

  it('offers to read the lines again when none were read, and asks the server to', async () => {
    const empty = { ...READING, read: { ...READ, items: [] } } as unknown as InvoiceReading
    renderIt({}, [empty])
    expect(await screen.findByText(/No lines were read from this invoice/)).toBeInTheDocument()
    // The server's answer has the lines now, and the list of readings is read again after it.
    vi.mocked(raw.post).mockResolvedValue(READING)
    vi.mocked(raw.get).mockImplementation(async (path: string) => (path.includes('/invoices/') ? { results: [READING], next: null } : { pages: 1, filename: 'lunch.jpeg' }))
    await userEvent.click(screen.getByRole('button', { name: 'Read the lines again' }))
    expect(raw.post).toHaveBeenCalledWith(expect.stringContaining('/reread/'), {})
    // The form shows the new lines, not the empty ones it started with.
    expect(await screen.findByLabelText('Item of line 1')).toHaveValue('Biryani')
    expect(screen.queryByText(/No lines were read from this invoice/)).not.toBeInTheDocument()
  })

  it('selects the party already on file when the invoice names it in other words, instead of offering to add it again', async () => {
    const unmatched = { ...READING, suggested_party: null, read: { ...READ, supplier_name: 'JUBILANT FOODWORKS LTD.' } } as unknown as InvoiceReading
    renderIt({}, [unmatched])
    expect(await screen.findByText(/Matched to Jubilant FoodWorks Limited, already on file/)).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Supplier' })).toHaveValue('p1')
    expect(screen.queryByLabelText('GSTIN (blank if unregistered)')).not.toBeInTheDocument()
  })

  it('warns when the invoice is made out to someone other than the client', async () => {
    renderIt()
    // The client is Acme; the invoice says Acme Traders, which is the same business, so no warning.
    await screen.findByRole('combobox', { name: 'Supplier' })
    expect(screen.queryByText(/as the buyer, not/)).not.toBeInTheDocument()
    const other = { ...READING, read: { ...READ, buyer_name: 'S.B.H Dryfruits' } } as unknown as InvoiceReading
    cleanup()
    renderIt({}, [other])
    expect(await screen.findByText(/names “S.B.H Dryfruits” as the buyer, not Acme\. If Acme sold to them, this is a sale/)).toBeInTheDocument()
  })

  it('takes the client’s trade name as the client', async () => {
    const other = { ...READING, read: { ...READ, buyer_name: 'Namuna Holidays' } } as unknown as InvoiceReading
    renderIt({}, [other], [], undefined, { trade_name: 'Namuna Holidays' })
    await screen.findByRole('combobox', { name: 'Supplier' })
    expect(screen.queryByText(/as the buyer, not/)).not.toBeInTheDocument()
  })

  it('says only Save while the type is not known, and fills the party from the invoice once it is chosen', async () => {
    const unsure = {
      ...READING,
      kind: '',
      suggested_party: null,
      read: { ...READ, suggested_kind: '', supplier_name: 'Brand New Supplier', supplier_gstin: '27AAAAA0000A1Z5' },
    } as unknown as InvoiceReading
    renderIt({}, [unsure])
    expect(await screen.findByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Voucher type' })).toHaveValue('')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Voucher type' }), 'PURCHASE')
    // Not on file, so the new-supplier panel opens with what the invoice printed.
    const added = within(await screen.findByRole('group', { name: 'New supplier' }))
    expect(added.getByDisplayValue('Brand New Supplier')).toBeInTheDocument()
    expect(added.getByDisplayValue('27AAAAA0000A1Z5')).toBeInTheDocument()
  })

  it('does not call it a purchase, or pick the Purchases ledger, while the type is not known', async () => {
    const unsure = { ...READING, kind: '', suggested_party: null, read: { ...READ, suggested_kind: '', expense_hint: '' } } as unknown as InvoiceReading
    renderIt({}, [unsure])
    expect(await screen.findByRole('heading', { name: /^Invoice/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Books' }))
    expect(screen.queryByRole('heading', { name: /Purchase invoice/ })).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('Purchases')).not.toBeInTheDocument()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Voucher type' }), 'SALES')
    expect(await screen.findByPlaceholderText('Sales')).toBeInTheDocument()
  })

  it('shows the document in words, and offers only pages of details the bill has something on', async () => {
    const wordy = {
      ...READING,
      read: { ...READ, details: { document_type: 'tax_invoice', notes: 'Goods once sold will not be taken back.', po_number: 'PO-9' } },
    } as unknown as InvoiceReading
    renderIt({}, [wordy])
    const tabs = await screen.findByRole('tablist', { name: 'Pages of details' })
    expect(within(tabs).getAllByRole('tab').map((t) => t.textContent)).toEqual(['Party', 'Order and e-invoice', 'Payment', 'This client, as printed', 'Books'])
    await userEvent.click(within(tabs).getByRole('tab', { name: 'Order and e-invoice' }))
    expect(screen.getByLabelText('Document type')).toHaveDisplayValue('Tax invoice')
    expect(screen.getByLabelText('PO no.')).toHaveValue('PO-9')
    // A detail the bill does not have is added by searching for it, and its page opens.
    await userEvent.click(screen.getByRole('button', { name: 'Add detail' }))
    await userEvent.type(await screen.findByLabelText('Find a field'), 'vehicle{Enter}')
    expect(await screen.findByLabelText('Vehicle no.')).toHaveFocus()
    expect(screen.getByRole('tab', { name: 'Transport' })).toHaveAttribute('aria-selected', 'true')
  })

  it('shows the buyer as the party on a sale', async () => {
    const sale = { ...READING, kind: 'SALES', suggested_party: null, read: { ...READ, supplier_name: 'Acme Traders', buyer_name: 'New Customer Stores' } } as unknown as InvoiceReading
    renderIt({}, [sale])
    expect(await screen.findByRole('combobox', { name: 'Customer' })).toBeInTheDocument()
    expect(screen.getByLabelText('Name on the bill')).toHaveValue('New Customer Stores')
  })

  it('hides and shows the receipt viewer', async () => {
    renderIt()
    await userEvent.click(await screen.findByRole('button', { name: 'Hide the bill' }))
    expect(screen.queryByRole('complementary', { name: 'Receipt' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show the bill' }))
    expect(screen.getByRole('complementary', { name: 'Receipt' })).toBeInTheDocument()
  })

  it('keeps every line and detail when it is saved, and goes on to the next file', async () => {
    const full = {
      ...READING,
      read: { ...READ, taxable_paise: 100000, total_paise: 100000, details: { vehicle_no: 'MH12AB1234', po_date: '2026-09-20' }, items: READ.items.map((i, n) => (n === 0 ? { ...i, boxes: '3', batch_no: 'B7', cgst_paise: 1500 } : i)) },
    } as unknown as InvoiceReading
    const next = { ...READING, id: 'r2', filename: 'dinner.jpeg' } as unknown as InvoiceReading
    renderIt({}, [full, next])
    vi.mocked(raw.post).mockResolvedValue({ voucher_type: 'Purchase', entry_no: 4, reference: '80154' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save & next' }))

    await waitFor(() => expect(raw.post).toHaveBeenCalled())
    const body = vi.mocked(raw.post).mock.calls[0]![1] as Record<string, unknown>
    expect(body.items).toEqual([
      expect.objectContaining({ description: 'Biryani', boxes: '3', batch_no: 'B7', cgst_paise: 1500, gst_rate: 5 }),
      expect.objectContaining({ description: 'Thali', amount_paise: 40000 }),
    ])
    expect(body.details).toMatchObject({ vehicle_no: 'MH12AB1234', po_date: '2026-09-20', supplier_address: 'Silver Stone, Handewadi, Pune', buyer_gstin: '27AAACB2230M1ZT' })
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(expect.objectContaining({ params: { clientId: 'c1', itemId: 'r2' } })))
  })

  it('says when the figures do not add up to the total on the bill', async () => {
    renderIt()
    expect(await screen.findByRole('status', { name: 'Check against the bill' })).toHaveTextContent('₹83.00 less than the bill’s total of ₹1,083.00')
  })

  it('carries a changed line into the value, the tax and the total', async () => {
    const taxed = { ...READING, read: { ...READ, cgst_paise: 2500, sgst_paise: 2500, total_paise: 105000 } } as unknown as InvoiceReading
    renderIt({}, [taxed])
    const status = await screen.findByRole('status', { name: 'Check against the bill' })
    expect(status).toHaveTextContent('Adds up to the total on the bill')
    const qty = screen.getByLabelText('Qty of line 1')
    await userEvent.clear(qty)
    await userEvent.type(qty, '4')
    expect(screen.getByLabelText('Amount of line 1')).toHaveValue('1200.00')
    const totals = screen.getByRole('region', { name: 'What this comes to' })
    expect(totals).toHaveTextContent('Before GST₹1,600.00')
    expect(screen.getByLabelText('CGST')).toHaveValue('40.00')
    expect(totals).toHaveTextContent('Total₹1,680.00')
    expect(status).toHaveTextContent('₹630.00 more than the bill’s total')
  })

  it('makes the tax from a GST rate typed on the lines of a bill that shows none', async () => {
    const untaxed = { ...READING, read: { ...READ, total_paise: 100000, items: READ.items.map((i) => ({ ...i, gst_rate: null })) } } as unknown as InvoiceReading
    renderIt({}, [untaxed])
    await userEvent.type(await screen.findByLabelText('GST % of line 1'), '5')
    const totals = screen.getByRole('region', { name: 'What this comes to' })
    expect(totals).toHaveTextContent('Before GST₹1,000.00')
    expect(totals).toHaveTextContent('Total₹1,030.00')
  })

  it('shows a total for a bill read with no value before GST, and says where it came from', async () => {
    const bare = { ...READING, proved: false, checks: [{ name: 'amounts_found', ok: false, detail: 'The taxable value or the total could not be found.' }], read: { ...READ, taxable_paise: null, cgst_paise: 2500, sgst_paise: 2500, total_paise: 105000 } } as unknown as InvoiceReading
    renderIt({}, [bare])
    expect(await screen.findByRole('region', { name: 'What this comes to' })).toHaveTextContent('Total₹1,050.00')
    expect(screen.getByText(/its lines were added up/)).toBeInTheDocument()
    expect(screen.queryByText(/could not be found/)).not.toBeInTheDocument()
  })

  it('turns the lines ten at a time, and shows a line just added', async () => {
    const many = { ...READING, read: { ...READ, items: Array.from({ length: 20 }, (_, n) => ({ ...READ.items[1], description: `Item ${n + 1}`, amount_paise: 5000 })) } } as unknown as InvoiceReading
    renderIt({}, [many])
    expect(await screen.findByLabelText('Item of line 10')).toBeInTheDocument()
    expect(screen.queryByLabelText('Item of line 11')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add item' }))
    expect(await screen.findByLabelText('Item of line 21')).toBeInTheDocument()
  })

  it('says what to look at before saving', async () => {
    renderIt({}, [{ ...READING, proved: false, checks: [{ name: 'arithmetic', ok: false, detail: 'Taxable value plus tax does not equal the total.' }], read: { ...READ, unsure: ['invoice_date'] } } as unknown as InvoiceReading])
    await userEvent.click(await screen.findByRole('button', { name: /View alerts \(2\)/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Alerts' })
    expect(within(dialog).getByText('Taxable value plus tax does not equal the total.')).toBeInTheDocument()
    expect(within(dialog).getByText(/not sure of: invoice date/)).toBeInTheDocument()
  })

  it('says which product was chosen by its price, and that a product is to be chosen', async () => {
    const note = 'Gold Palm Oil 1 Ltr was chosen by its price: the bill does not say which product it is.'
    const ask = 'The bill does not say which product it is. It could be Gold Palm Oil or Gold Sunflower Oil. Choose the right one.'
    renderIt({}, [{ ...READING, proved: false, checks: [{ name: 'product_choice', ok: false, detail: ask }], read: { ...READ, details: { line_note: note } } } as unknown as InvoiceReading])
    await userEvent.click(await screen.findByRole('button', { name: /View alerts \(2\)/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Alerts' })
    expect(within(dialog).getByText(note)).toBeInTheDocument()
    expect(within(dialog).getByText(ask)).toBeInTheDocument()
  })

  it('on a new one asks for the receipt, reads it, and moves to its page', async () => {
    vi.mocked(raw.post).mockResolvedValue({ ...READING, id: 'r7' })
    renderIt({ as: 'new', itemId: 'new', kind: 'SALES' }, [])

    expect(await screen.findByRole('heading', { name: 'New sales invoice' })).toBeInTheDocument()
    expect(screen.getByText('Upload or drag and drop the receipt here')).toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText('Choose a receipt'), new File(['x'], 'bill.pdf', { type: 'application/pdf' }))

    await waitFor(() => expect(navigate).toHaveBeenCalledWith(expect.objectContaining({ params: { clientId: 'c1', itemId: 'r7' }, search: { as: 'reading' }, replace: true })))
    const form = vi.mocked(raw.post).mock.calls[0]![1] as FormData
    expect(form.get('book')).toBe('false')
  })

  it('opened from a GST difference, is filled in from the portal and keeps the way back when a receipt is added', async () => {
    historyState = { billFromGst: { kind: 'PURCHASE', name: 'New Mills', gstin: '27AAAPL1234C1ZE', own: '', reference: 'KP-95', date: '2025-06-14', taxable: 3000000, igst: 0, cgst: 270000, sgst: 270000, cess: 0 } }
    vi.mocked(raw.post).mockResolvedValue({ ...READING, id: 'r7' })
    renderIt({ as: 'new', itemId: 'new', kind: 'PURCHASE', back: 'run=g1', run: 'g1' }, [])

    expect(await screen.findByDisplayValue('KP-95')).toBeInTheDocument()
    expect(screen.getByDisplayValue('New Mills')).toBeInTheDocument()
    expect(screen.getByDisplayValue('30000.00')).toBeInTheDocument()
    expect(screen.getByText('GST reconciliation')).toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText('Choose a receipt'), new File(['x'], 'bill.pdf', { type: 'application/pdf' }))
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(expect.objectContaining({ search: { as: 'reading', back: 'run=g1', run: 'g1' } })))
  })

  it('shows a booked bill with what is on the books and a Save changes button', async () => {
    const bill = {
      id: 'b1', kind: 'PURCHASE', party: 'p1', party_name: 'Jubilant FoodWorks Limited', reference: '80154', bill_date: '2026-09-27', due_date: null,
      taxable_paise: 100000, cgst_paise: 0, sgst_paise: 0, igst_paise: 0, cess_paise: 0, round_off_paise: 0, tds_paise: 0, rcm: false,
      total_paise: 100000, total_display: '₹1,000.00', open_paise: 100000, open_display: '₹1,000.00', document: 'd1', has_document: true, is_locked: false,
      voucher_type: 'Purchase', entry_no: 7, lines: [], allocations: [],
    } as unknown as BillDetail
    renderIt({ as: 'bill', itemId: 'b1' }, [{ ...READING, status: 'BOOKED', bill: 'b1' } as unknown as InvoiceReading], [bill as unknown as Bill], bill)

    expect(await screen.findByRole('button', { name: 'Save changes' })).toBeInTheDocument()
    const books = screen.getByRole('region', { name: 'On the books' })
    expect(within(books).getByText('Nothing yet. A payment from the bank statement will settle it.')).toBeInTheDocument()
    expect(screen.getByText('Purchase No. 7')).toBeInTheDocument()
  })

  it.each([
    ['posted item by item', ['Purchases - Biryani', 'Purchases - Thali'], [{ ledger: 'l1', amount_paise: 100000 }], true],
    ['split over two ledgers', ['Purchases', 'Food & Beverages Expenses'], [{ ledger: 'i1', amount_paise: 60000 }, { ledger: 'i2', amount_paise: 40000 }], false],
  ])('changes a bill that was %s without asking for its ledgers again', async (_how, names, heads, itemwise) => {
    const lines = names.map((ledger_name, n) => ({ id: `n${n}`, ledger_account: `i${n + 1}`, ledger_name, ledger_group: 'PURCHASE', direction: 'DR', amount_paise: n ? 40000 : 60000, party: null, tds_section: '' }))
    lines.push({ ...lines[0]!, id: 'tax', ledger_account: 't1', ledger_name: 'Input IGST', ledger_group: 'DUTIES_TAXES', amount_paise: 5000 })
    const bill = {
      id: 'b1', kind: 'PURCHASE', party: 'p1', party_name: 'Jubilant FoodWorks Limited', reference: '80154', bill_date: '2026-09-27', due_date: null, narration: 'Lunch',
      taxable_paise: 100000, cgst_paise: 0, sgst_paise: 0, igst_paise: 5000, cess_paise: 0, round_off_paise: 0, tds_paise: 0, rcm: false,
      total_paise: 105000, total_display: '', open_paise: 100000, open_display: '', document: null, has_document: false, is_locked: false,
      voucher_type: 'Purchase', entry_no: 7, lines, allocations: [], items: READ.items, details: { vehicle_no: 'MH12' },
    } as unknown as BillDetail
    LEDGERS.push(ledger('i1', names[0]!, 'PURCHASE'), ledger('i2', names[1]!, 'PURCHASE'))
    renderIt({ as: 'bill', itemId: 'b1' }, [], [bill as unknown as Bill], bill)
    LEDGERS.splice(-2)
    vi.mocked(raw.post).mockResolvedValue({ voucher_type: 'Purchase', entry_no: 7, reference: '80154' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalled())
    expect(vi.mocked(raw.post).mock.calls[0]![1]).toMatchObject({ heads, itemwise, narration: 'Lunch', details: { vehicle_no: 'MH12' } })
  })

  it('starts a credit note from the sales ledger it was posted to', () => {
    const note = { id: 'n1', kind: 'CREDIT_NOTE', taxable_paise: 5000, lines: [{ ledger_account: 's1', ledger_name: 'Sales', ledger_group: 'SALES', party: null, direction: 'DR', amount_paise: 5000 }] }
    expect(prefillOfBill(note as unknown as BillDetail, undefined).headLedger).toBe('s1')
  })
})
