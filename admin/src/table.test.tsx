import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { left } from './Billing'
import { csv, DataTable, holds, type Column } from './table'
import { useLoad } from './ui'
import { measureColumns, time, type FirmUsage } from './usage'
import { difference, rupees } from './words'

interface Row {
  name: string
  n: number | null
}
const COLUMNS: Column<Row>[] = [
  { key: 'name', label: 'Name', value: (r) => r.name, cell: (r) => r.name },
  { key: 'n', label: 'Count', kind: 'number', value: (r) => r.n, cell: (r) => r.n ?? '—', total: (rows) => rows.reduce((s, r) => s + (r.n ?? 0), 0) },
]
const ROWS = [{ name: 'Bee', n: 9 }, { name: 'ant', n: 10 }, { name: 'Cat', n: null }]
const names = () => screen.getAllByRole('row').slice(1).map((r) => within(r).queryAllByRole('cell')[0]?.textContent)
const show = (rows: Row[] | null) => render(<DataTable name="T" search="Find" columns={COLUMNS} rows={rows} rowKey={(r) => r.name} />)

describe('the table', () => {
  it('sorts figures largest first, then the other way, with unknowns last both times', () => {
    show(ROWS)
    fireEvent.click(screen.getByRole('button', { name: 'Count' }))
    expect(names()).toEqual(['ant', 'Bee', 'Cat', 'Total'])
    expect(screen.getByRole('columnheader', { name: /Count/ })).toHaveAttribute('aria-sort', 'descending')
    fireEvent.click(screen.getByRole('button', { name: /Count/ }))
    expect(names()).toEqual(['Bee', 'ant', 'Cat', 'Total'])
  })

  it('adds up only the rows that are found', () => {
    show([...ROWS, { name: 'Anteater', n: 5 }])
    fireEvent.change(screen.getByLabelText('Find'), { target: { value: 'ant' } })
    expect(names()).toEqual(['ant', 'Anteater', 'Total'])
    expect(screen.getByText('15')).toBeInTheDocument()
  })

  it('tells loading, empty and not found apart', () => {
    const { rerender } = show(null)
    expect(screen.getByRole('table')).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByText('Nothing here yet.')).toBeNull()
    rerender(<DataTable name="T" search="Find" columns={COLUMNS} rows={[]} rowKey={(r) => r.name} />)
    expect(screen.getByText('Nothing here yet.')).toBeInTheDocument()
    rerender(<DataTable name="T" search="Find" columns={COLUMNS} rows={ROWS} rowKey={(r) => r.name} />)
    fireEvent.change(screen.getByLabelText('Find'), { target: { value: 'zebra' } })
    expect(screen.getByText('Nothing matches “zebra”.')).toBeInTheDocument()
  })

  it('shows fifty rows at a time and totals them all', () => {
    show(Array.from({ length: 120 }, (_, i) => ({ name: `Row ${i}`, n: 1 })))
    expect(names()).toHaveLength(51)
    expect(screen.getByText('120', { selector: 'tfoot td' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(names()[0]).toBe('Row 50')
  })

  it('writes a file a spreadsheet cannot be made to run', () => {
    expect(csv([{ name: '=HYPERLINK("x")', n: 1 }], COLUMNS)).toBe('"Name","Count"\r\n"\'=HYPERLINK(""x"")","1"')
  })
})

describe('what a table exports and finds', () => {
  const [cost] = measureColumns<FirmUsage>()
  const use = { ai_cost_micro_usd: 280_000 } as FirmUsage

  it('downloads measures in the unit its heading names', () => {
    expect(csv([use], [cost!])).toBe('"AI cost (USD)"\r\n"0.28"')
  })
  it('searches words and dates as written, never the digits behind a figure', () => {
    const on: Column<FirmUsage> = { key: 'on', label: 'On', value: () => '2026-12-22', cell: () => '' }
    expect(holds(use, [cost!, on], '0.28')).toBe(false)
    expect(holds(use, [cost!, on], '22 dec')).toBe(true)
  })
  it('counts an uninvoiced firm as a loss, so the billing columns agree with each other', () => {
    const firms = [{ invoiced_paise: null, cost_paise: 900 }, { invoiced_paise: 5000, cost_paise: 100 }]
    expect(firms.reduce((n, f) => n + left(f), 0)).toBe(5000 - 1000)
  })
  it("never shows one month's figures under another's name", async () => {
    const waiting: Record<string, (v: string) => void> = {}
    const Shown = ({ month }: { month: string }) => <p>{useLoad(() => new Promise<string>((done) => (waiting[month] = done)), month).data ?? 'loading'}</p>
    const { rerender } = render(<Shown month="11" />)
    waiting['11']!('November')
    expect(await screen.findByText('November')).toBeInTheDocument()
    rerender(<Shown month="12" />)
    expect(screen.getByText('loading')).toBeInTheDocument()
  })
})

describe('words', () => {
  it('writes rupees with Indian grouping and two decimals', () => {
    expect(rupees(12_345_678)).toBe('₹1,23,456.78')
    expect(rupees(-5_000)).toBe('−₹50.00')
  })
  it('writes durations so they compare down a column', () => {
    expect([0, 400, 9_400, 185_000, 3_840_000].map(time)).toEqual(['0s', '< 1s', '9s', '3m 05s', '1h 04m'])
  })
  it('says only what differs between before and after', () => {
    expect(difference({ role: 'STAFF', is_active: true }, { role: 'SENIOR_CA', is_active: true })).toBe('role: Staff to Senior CA')
  })
})
