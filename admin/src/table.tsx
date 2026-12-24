import { useMemo, useState, type ReactNode } from 'react'
import { tell } from './feedback'
import { when } from './words'

export type Kind = 'text' | 'number' | 'action'
export interface Column<T> {
  key: string
  label: string
  /** Numbers line up on the right, under a heading that does the same. */
  kind?: Kind
  cell: (row: T) => ReactNode
  /** What to sort, search and copy by. A column without it can be none of those. */
  value?: (row: T) => string | number | null
  /** The figure in the closing line, for columns that can be added up. */
  total?: (rows: T[]) => ReactNode
  hint?: string
  /** What a bare figure is counted in, for the heading of a downloaded file, where there is no ₹ or MB beside it. */
  unit?: string
}
export interface Sort {
  key: string
  down: boolean
}

export function sorted<T>(rows: T[], columns: Column<T>[], sort: Sort | null): T[] {
  const value = sort && columns.find((c) => c.key === sort.key)?.value
  if (!sort || !value) return rows
  return [...rows].sort((a, b) => {
    const x = value(a)
    const y = value(b)
    // An unknown is not a small number: it goes last whichever way the column is sorted.
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1
    const order = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'en-IN', { numeric: true, sensitivity: 'base' })
    return sort.down ? -order : order
  })
}

/** Whether a row holds the words, going by what is read on screen: never a figure's hidden digits, and a date as it is written. */
export function holds<T>(row: T, columns: Column<T>[], wanted: string): boolean {
  return columns.some((c) => {
    const v = c.kind === 'number' ? null : c.value?.(row)
    if (typeof v !== 'string') return false
    return `${v} ${/^\d{4}-\d{2}-\d{2}/.test(v) ? when(v) : ''}`.toLowerCase().includes(wanted)
  })
}

export function csv<T>(rows: T[], columns: Column<T>[]): string {
  const usable = columns.filter((c) => c.value)
  // A leading = + - @ would run as a formula when the file is opened in a spreadsheet.
  const quote = (v: string | number | null) => `"${(typeof v === 'string' && /^[=+\-@\t\r]/.test(v) ? `'${v}` : String(v ?? '')).replace(/"/g, '""')}"`
  return [usable.map((c) => quote(c.unit ? `${c.label} (${c.unit})` : c.label)), ...rows.map((r) => usable.map((c) => quote(c.value!(r))))].map((line) => line.join(',')).join('\r\n')
}

function save(name: string, text: string) {
  const url = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `${name}.csv`
  a.click()
  URL.revokeObjectURL(url)
  tell(`${name}.csv downloaded`)
}

const PAGE = 50

interface Props<T> {
  /** Names the table for a screen reader, and the file it is downloaded as. */
  name: string
  columns: Column<T>[]
  /** Null while they are still being fetched. */
  rows: T[] | null
  rowKey: (row: T) => string
  start?: Sort
  search?: string
  empty?: string
  filters?: ReactNode
  /** What opens beneath a row, if anything. */
  under?: (row: T) => ReactNode
  note?: ReactNode
  download?: boolean
}

export function DataTable<T>({ name, columns, rows, rowKey, start, search, empty = 'Nothing here yet.', filters, under, note, download = true }: Props<T>) {
  const [sort, setSort] = useState<Sort | null>(start ?? null)
  const [words, setWords] = useState('')
  const [page, setPage] = useState(0)

  const found = useMemo(() => {
    const wanted = words.trim().toLowerCase()
    const kept = wanted ? (rows ?? []).filter((r) => holds(r, columns, wanted)) : (rows ?? [])
    return sorted(kept, columns, sort)
  }, [rows, words, sort, columns])

  const pages = Math.max(1, Math.ceil(found.length / PAGE))
  const at = Math.min(page, pages - 1)
  const shown = found.slice(at * PAGE, (at + 1) * PAGE)
  const totals = found.length > 1 && columns.some((c) => c.total)

  function by(column: Column<T>) {
    setPage(0)
    // Figures are ranked largest first; names start at A.
    setSort((now) => (now?.key === column.key ? { key: column.key, down: !now.down } : { key: column.key, down: column.kind === 'number' }))
  }

  const tally = (
    <>
      <span className="count">{rows ? `${found.length.toLocaleString('en-IN')} ${found.length === 1 ? 'row' : 'rows'}` : ''}</span>
      {download && (
        <button className="quiet" disabled={!found.length} onClick={() => save(name.toLowerCase().replace(/[^a-z0-9]+/g, '-'), csv(found, columns))}>
          Download CSV
        </button>
      )}
    </>
  )
  // With nothing to search or filter there is no bar on top, so the count and the download go underneath.
  const below = download && !search && !filters && found.length > 0

  return (
    <div className="sheet">
      {(search || filters) && (
        <div className="toolbar">
          {search && (
            <input
              type="search"
              aria-label={search}
              placeholder={search}
              value={words}
              onChange={(e) => {
                setWords(e.target.value)
                setPage(0)
              }}
            />
          )}
          {filters}
          {tally}
        </div>
      )}
      <div className="scroll">
        <table aria-label={name} aria-busy={rows === null}>
          <thead>
            <tr>
              {columns.map((c) => {
                const active = sort?.key === c.key
                return (
                  <th key={c.key} scope="col" className={c.kind} title={c.hint} aria-sort={active ? (sort.down ? 'descending' : 'ascending') : undefined}>
                    {c.value ? (
                      <button className="head" onClick={() => by(c)}>
                        {c.label}
                        <span aria-hidden="true" className="arrow">
                          {active ? (sort.down ? '▼' : '▲') : ''}
                        </span>
                      </button>
                    ) : (
                      c.label
                    )}
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {rows === null
              ? [0, 1, 2].map((n) => (
                  <tr key={n} className="waiting">
                    {columns.map((c) => (
                      <td key={c.key}>
                        <i />
                      </td>
                    ))}
                  </tr>
                ))
              : !shown.length && (
                  <tr>
                    <td colSpan={columns.length} className="nothing">
                      {words ? `Nothing matches “${words}”.` : empty}
                    </td>
                  </tr>
                )}
            {shown.map((r) => {
              const more = under?.(r)
              return [
                <tr key={rowKey(r)} className={more ? 'open' : undefined}>
                  {columns.map((c) => (
                    <td key={c.key} className={[c.kind, sort?.key === c.key ? 'sorted' : ''].filter(Boolean).join(' ') || undefined}>
                      {c.cell(r)}
                    </td>
                  ))}
                </tr>,
                more ? (
                  <tr key={`${rowKey(r)}:under`} className="under">
                    <td colSpan={columns.length}>{more}</td>
                  </tr>
                ) : null,
              ]
            })}
          </tbody>
          {totals && (
            <tfoot>
              <tr>
                {columns.map((c, i) => (
                  <td key={c.key} className={c.kind}>
                    {c.total ? c.total(found) : i === 0 ? 'Total' : ''}
                  </td>
                ))}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      {(note || pages > 1 || below) && (
        <div className="foot">
          <span>{note}</span>
          {below && <span className="pager">{tally}</span>}
          {pages > 1 && (
            <span className="pager">
              <button disabled={at === 0} onClick={() => setPage(at - 1)}>
                Previous
              </button>
              {at * PAGE + 1}–{Math.min((at + 1) * PAGE, found.length)} of {found.length.toLocaleString('en-IN')}
              <button disabled={at === pages - 1} onClick={() => setPage(at + 1)}>
                Next
              </button>
            </span>
          )}
        </div>
      )}
    </div>
  )
}
