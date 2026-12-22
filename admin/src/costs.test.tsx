import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { get, post } from './api'
import { ceiling, Columns, Split } from './charts'
import { Costs } from './Costs'
import { Home } from './Home'
import { shortRupees } from './words'

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), get: vi.fn(), post: vi.fn() }))

const CATEGORIES = [{ key: 'ai', name: 'AI' }, { key: 'server', name: 'Server' }]
const amounts = (ai: number, server: number, credit = 0) => ({ gross_paise: ai + server, credit_paise: credit, net_paise: ai + server - credit, by: { ai, server }, gross_cents: Math.round((ai + server) / 90), credit_cents: Math.round(credit / 90), net_cents: Math.round((ai + server - credit) / 90), by_cents: { ai: Math.round(ai / 90), server: Math.round(server / 90) } })
const COSTS = {
  month: '2026-12', total: amounts(3000, 7001, 7001), unsplit: amounts(0, 1), invoiced_paise: 50_000, open: true, since: '2026-12-10', rate: '90', aws: 'running', aws_taken_at: null,
  firms: [{ firm_id: 'f1', name: 'Sample Firm', invoiced_paise: 50_000, ...amounts(3000, 7000) }],
  lines: [{ id: 'l1', vendor: 'AWS', service: 'Compute', category: 'server', kind: 'running', original: '$0.7779', rate: '90', split: 'processor and database time', unsplit_paise: 1, why: 'Work that belonged to no firm.', reference: '', share_paise: null, ...amounts(0, 7001, 7001) }],
  trend: [{ month: '2026-11', invoiced_paise: 0, ...amounts(0, 0) }, { month: '2026-12', invoiced_paise: 50_000, ...amounts(3000, 7001) }],
  ai: { work: [], days: [], billed_paise: null, recorded_paise: null }, categories: CATEGORIES,
}
const ALERT = { key: 'k1', tone: 'bad', title: 'Invoice overdue', detail: 'AC/1 was due', firm_id: 'f1', firm_name: 'Sample Firm', go: 'invoices/i1' }

const CREDITS = { left: { cents: 4598, paise: 413_820 }, used: { cents: 12264, paise: 1_103_760 }, daily: { cents: 97, paise: 8730 }, pace_month: '2026-12', until: '2027-02-07' }

function serve(path: string) {
  if (path === '/admin-api/costs/credits') return Promise.resolve(CREDITS)
  if (path.startsWith('/admin-api/costs?')) return Promise.resolve(COSTS)
  if (path === '/admin-api/costs/bills') return Promise.resolve({ bills: [], rules: { none: 'not divided', firm: 'one firm' }, categories: CATEGORIES.map((c) => ({ ...c, split: 'none' })), vendors: ['Example AI'], models: ['example-model'] })
  if (path === '/admin-api/firms') return Promise.resolve({ firms: [{ id: 'f1', name: 'Sample Firm' }] })
  if (path === '/admin-api/alerts') return Promise.resolve({ alerts: [ALERT] })
  return Promise.resolve({ recurring_paise: 123_400, from_month: '2026-11', paying: 1, trials: 0, no_plan: 0, trials_ended: 0, trials_kept: 0, lost: 0 })
}

describe('costs', () => {
  beforeEach(() => {
    vi.mocked(get).mockReset().mockImplementation(serve as never)
    vi.mocked(post).mockReset().mockResolvedValue({ open: false, added: 2 } as never)
  })

  it('says how the parts make the whole, and shows what was not divided as its own row', async () => {
    const open = vi.fn()
    render(<Costs openFirm={open} />)
    expect((await screen.findByText(/make the whole/)).textContent).toBe('₹100.00 for firms and ₹0.01 not divided make the whole ₹100.01.')
    fireEvent.click(screen.getByRole('tab', { name: 'By firm' }))
    const table = screen.getByRole('table')
    expect(within(table).getByText('Not divided')).toBeInTheDocument()
    expect(within(table.querySelector('tfoot')!).getAllByText('₹100.01')).toHaveLength(1)
    fireEvent.click(within(table).getByRole('button', { name: 'Sample Firm' }))
    expect(open).toHaveBeenCalledWith('f1/costs')
  })

  it('gives the dollars under the rupees, and what is left of the credits', async () => {
    render(<Costs openFirm={vi.fn()} />)
    expect(await screen.findByText('$1.11 so far this month')).toBeInTheDocument()
    expect(await screen.findByText('₹4,138.20')).toBeInTheDocument()
    expect(screen.getByText('$45.98')).toBeInTheDocument()
    expect(screen.getByText('7 Feb 2027')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'By firm' }))
    expect(within(screen.getByRole('table').querySelector('tfoot')!).getAllByText('$1.11')).toHaveLength(1)
  })

  it('says so when AWS does not give the credits, and still shows the costs', async () => {
    vi.mocked(get).mockImplementation(((path: string) => (path === '/admin-api/costs/credits' ? Promise.resolve({ ...CREDITS, left: null, daily: null, until: null }) : serve(path))) as never)
    render(<Costs openFirm={vi.fn()} />)
    expect(await screen.findByText('AWS did not say')).toBeInTheDocument()
    expect(await screen.findByText(/make the whole/)).toBeInTheDocument()
  })

  it('sends a bill as typed, and reads the AWS bill only when asked', async () => {
    render(<Costs openFirm={vi.fn()} />)
    await screen.findByText(/make the whole/)
    expect(post).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Read AWS bill' }))
    expect(post).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Rupees to a dollar'), { target: { value: '91.2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Read it' }))
    expect(await screen.findByText('The AWS bill is in: 2 lines added.')).toBeInTheDocument()
    expect(post).toHaveBeenCalledWith('/admin-api/costs/aws', { month: expect.stringMatching(/^\d{4}-\d\d$/), rate: '91.2' })
    fireEvent.click(screen.getByRole('button', { name: 'Add a bill' }))
    fireEvent.change(await screen.findByLabelText('From'), { target: { value: 'Example AI' } })
    fireEvent.change(screen.getByLabelText('Amount before credits'), { target: { value: '12.34' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Add bill' }).at(-1)!)
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/admin-api/costs/bills', expect.objectContaining({ vendor: 'Example AI', gross: '12.34', end: expect.stringMatching(/-\d\d$/) })))
  })

  it('puts an alert away only with a reason', async () => {
    render(<Home go={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Put away' }))
    const button = screen.getAllByRole('button', { name: 'Put away' })[0]!
    expect(button).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reason, kept permanently'), { target: { value: 'called them' } })
    fireEvent.click(button)
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/alerts', { key: 'k1', reason: 'called them' }))
  })

  it('shows the figures of a column to the keyboard as to the pointer', () => {
    const parts = (a: number, b: number) => [{ key: 'ai', name: 'AI', color: 'red', paise: a }, { key: 'server', name: 'Server', color: 'blue', paise: b }]
    render(<Columns name="Cost" empty="None" groups={[{ key: '1', short: 'Nov', long: 'November 2026', parts: parts(0, 500) }, { key: '2', short: 'Dec', long: 'December 2026', parts: parts(100, 250) }]} />)
    const button = screen.getByRole('button', { name: 'December 2026: ₹3.50' })
    fireEvent.focus(button)
    expect(within(button).getByText('₹2.50')).toBeInTheDocument()
    fireEvent.blur(button)
    expect(within(button).queryByText('₹2.50')).toBeNull()
  })

  it('has a round scale, and words instead of an empty chart', () => {
    expect([1, 11, 250, 401, 999, 0].map(ceiling)).toEqual([1, 20, 400, 600, 1000, 100])
    expect([950, 125_000, 34_000_000].map(shortRupees)).toEqual(['₹9.5', '₹1.3k', '₹3.4 L'])
    render(<Split parts={[]} empty="No costs yet." />)
    expect(screen.getByText('No costs yet.')).toBeInTheDocument()
  })
})
