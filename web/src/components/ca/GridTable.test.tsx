import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setAllPageSize } from '@/lib/pageSizes'
import { setSaver } from '@/platform/download'
import { csvCell, GridTable, type GridColumn } from './GridTable'

interface Row { id: string; name: string; paise: number | null }
const ROWS: Row[] = Array.from({ length: 24 }, (_, n) => ({ id: `r${n + 1}`, name: `Party ${n + 1}`, paise: n === 3 ? null : (24 - n) * 100_000 }))
const COLUMNS: GridColumn<Row>[] = [
  { key: 'name', header: 'Party', optional: false, value: (r) => r.name },
  { key: 'amount', header: 'Amount', align: 'right', value: (r) => r.paise, text: (r) => (r.paise == null ? '' : (r.paise / 100).toLocaleString('en-IN')), total: (rows) => `${rows.length} rows` },
]

function Table({ onPick = () => {} }: { onPick?: (keys: Set<string>) => void }) {
  const [picked, setPicked] = useState<Set<string>>(new Set())
  return <GridTable id="t" caption="Parties" section="purchases" columns={COLUMNS} rows={ROWS} rowKey={(r) => r.id} rowName={(r) => r.name} selected={picked} onSelect={(k) => { setPicked(k); onPick(k) }} exportName="Parties" />
}
const names = () => within(screen.getByRole('table')).getAllByRole('checkbox').slice(1).map((c) => c.getAttribute('aria-label')!.replace('Select ', ''))

beforeEach(() => {
  localStorage.clear()
  setAllPageSize(null)
})

describe('GridTable', () => {
  it('shows ten rows at a time, numbered on from the page before', async () => {
    render(<Table />)
    expect(names()).toHaveLength(10)
    expect(screen.getByText('Showing 1–10 of 24')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Page 3' }))
    expect(names()).toEqual(['Party 21', 'Party 22', 'Party 23', 'Party 24'])
    await userEvent.selectOptions(screen.getByLabelText('Rows per page'), '25')
    expect(names()).toHaveLength(24)
  })

  it('searches a column over every page, commas or not, and totals what matches', async () => {
    render(<Table />)
    await userEvent.type(screen.getByLabelText('Search Amount'), '24000')
    expect(names()).toEqual(['Party 1'])
    expect(screen.getByText('1 rows')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Clear column searches/ }))
    expect(names()).toHaveLength(10)
  })

  it('sorts by the value, with blanks last both ways', async () => {
    render(<Table />)
    const sort = screen.getByRole('button', { name: 'Amount' })
    await userEvent.click(sort)
    expect(names()[0]).toBe('Party 24')
    await userEvent.click(sort)
    expect(names()[0]).toBe('Party 1')
    await userEvent.click(screen.getByRole('button', { name: 'Page 3' }))
    expect(names().at(-1)).toBe('Party 4')
  })

  it('picks only the rows on the page, and lets go of them when the list is narrowed', async () => {
    const onPick = vi.fn()
    render(<Table onPick={onPick} />)
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all' }))
    expect([...onPick.mock.lastCall![0]]).toHaveLength(10)
    await userEvent.type(screen.getByLabelText('Search Party'), '2')
    expect([...onPick.mock.lastCall![0]]).toHaveLength(0)
  })

  it('remembers a column switched off', async () => {
    const first = render(<Table />)
    await userEvent.click(screen.getByRole('button', { name: 'Columns' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Amount' }))
    first.unmount()
    render(<Table />)
    expect(screen.queryByRole('columnheader', { name: 'Amount' })).not.toBeInTheDocument()
  })

  it('downloads what matches, and never a formula', async () => {
    const save = vi.fn(async (_name: string, _blob: Blob) => {})
    setSaver(save)
    render(<Table />)
    await userEvent.type(screen.getByLabelText('Search Party'), 'Party 24')
    await userEvent.click(screen.getByRole('button', { name: 'Export' }))
    expect(save.mock.calls[0]![0]).toBe('Parties.csv')
    expect(save.mock.calls[0]![1].size).toBeGreaterThan(20)
    expect(csvCell('=1+1')).toBe("'=1+1")
    expect(csvCell('-1,250.00')).toBe('"-1,250.00"')
  })

  const plainTable = (more: Partial<Parameters<typeof GridTable<Row>>[0]>) => (
    <GridTable id="p" caption="Parties" section="purchases" columns={COLUMNS} rows={ROWS} rowKey={(r) => r.id} rowName={(r) => r.name} {...more} />
  )

  it('opens a row from the row, not from a link or button inside it', async () => {
    const onOpen = vi.fn()
    const columns: GridColumn<Row>[] = [...COLUMNS, { key: 'go', header: 'Go', cell: (r) => <button type="button">Go {r.name}</button> }]
    render(plainTable({ columns, onOpen }))
    await userEvent.click(screen.getByRole('button', { name: 'Go Party 2' }))
    expect(onOpen).not.toHaveBeenCalled()
    await userEvent.click(screen.getByText('Party 2'))
    expect(onOpen).toHaveBeenCalledWith(ROWS[1])
  })

  it('ticks only the rows that may be ticked', async () => {
    const onSelect = vi.fn()
    render(plainTable({ selected: new Set(), onSelect, canSelect: (r) => r.id === 'r2' }))
    expect(screen.queryByRole('checkbox', { name: 'Select Party 1' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all' }))
    expect([...onSelect.mock.lastCall![0]]).toEqual(['r2'])
  })

  it('draws what is open under its row, and keeps a list in its own order when that means something', () => {
    render(plainTable({ detail: (r) => (r.id === 'r2' ? <p>More about it</p> : undefined), unsorted: true }))
    expect(screen.getByRole('row', { name: /Party 2/ }).nextElementSibling).toHaveTextContent('More about it')
    expect(screen.queryByRole('button', { name: 'Party' })).not.toBeInTheDocument()
  })

  it('numbers a page from the server from where it starts, and does not offer to search it', async () => {
    const setPage = vi.fn()
    render(plainTable({ rows: ROWS.slice(0, 3), exportName: 'Parties', server: { page: 3, pages: 5, total: 43, size: 10, setPage } }))
    expect(screen.getByText('Showing 21–30 of 43')).toBeInTheDocument()
    expect(within(screen.getByRole('row', { name: /Party 1/ })).getByText('21')).toBeInTheDocument()
    expect(screen.queryByLabelText('Search Party')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Export' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Page 4' }))
    expect(setPage).toHaveBeenCalledWith(4)
    await userEvent.selectOptions(screen.getByLabelText('Rows per page'), '100')
    expect(setPage).toHaveBeenLastCalledWith(1)
  })

  it('hands the bar the rows that match the column searches', async () => {
    render(plainTable({ toolbar: (matching, narrowed) => <p>{narrowed ? 'found' : 'all'} {matching.length}</p> }))
    expect(screen.getByText('all 24')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Search Party'), 'Party 24')
    expect(screen.getByText('found 1')).toBeInTheDocument()
  })

  it('turns to the page of a row it is asked to show', () => {
    render(plainTable({ reveal: 'r24' }))
    expect(screen.getByText('Party 24')).toBeInTheDocument()
  })

  it('is only a table when compact, with pages when it is long', () => {
    render(plainTable({ compact: true, defaultSort: { key: 'amount', dir: 'asc' } }))
    expect(screen.queryByRole('button', { name: 'Columns' })).not.toBeInTheDocument()
    expect(screen.queryByText('Sr no.')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Page 3' })).toBeInTheDocument()
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('Party 24')
  })

  it('shows the words given in place of an empty table, and a table that is still loading as loading', () => {
    const { rerender } = render(plainTable({ rows: [], instead: <p>No parties yet</p> }))
    expect(screen.getByText('No parties yet')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    rerender(plainTable({ rows: undefined, loading: true, instead: <p>No parties yet</p> }))
    expect(screen.getByRole('region', { name: 'Parties' })).toHaveAttribute('aria-busy', 'true')
  })
})
