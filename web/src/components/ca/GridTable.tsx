// The working table: a list a person searches, sorts, picks from and takes away.
//
// A solid heading, a search box under each column, rows ten (or twenty-five, fifty, a hundred) at a time with page numbers, a menu of
// columns, and a download of what is showing. Everything is done on rows already in the browser. A column says what its value is once;
// searching, sorting and the download all use it, so they never disagree with each other.

import { ArrowDown, ArrowUp, ChevronsUpDown, Columns3, Download, FilterX } from 'lucide-react'
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Pager, useFadeOnChange, usePaged } from '@/components/ca/Pager'
import { Button } from '@/components/ui/button'
import { Checkbox, Select } from '@/components/ui/controls'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { setSectionPageSize, SIZE_CHOICES, usePageSize, type PageSection } from '@/lib/pageSizes'
import { cn } from '@/lib/utils'
import { saveText } from '@/platform/download'

export interface GridColumn<T> {
  key: string
  header: string
  /** What the column holds, for sorting: an amount in paise, an ISO date, or words. Leave it out for a column that is only a picture. */
  value?: (row: T) => string | number | null | undefined
  /** The same as a person reads it ("01-10-2025", "1,180.00"), for searching and the download. Default: the value itself. */
  text?: (row: T) => string
  /** What the cell shows. Default: the text. */
  cell?: (row: T) => ReactNode
  align?: 'left' | 'right' | 'center'
  /** Can be switched off in the Columns menu. Default true. */
  optional?: boolean
  /** Starts switched off. */
  hidden?: boolean
  /** The foot of the column, over every row that matches. */
  total?: (rows: T[]) => ReactNode
  className?: string
  /** 1 = never hidden, 2 = hidden under 640px, 3 = hidden under 1024px. Default 1. */
  priority?: 1 | 2 | 3
  /** Only under 640px, in place of columns that do not fit there. Never in the Columns menu or the download. */
  phoneOnly?: boolean
  /** Keep this column in view while the table scrolls sideways. */
  sticky?: boolean
  /** A CSS width, e.g. '9rem'. */
  width?: string
}

/** A list the server pages: only this page's rows are here, so they cannot be searched, sorted or downloaded as if they were all. */
export interface ServerPages {
  page: number
  pages: number
  total: number
  size: number
  setPage: (page: number) => void
}

const HIDE: Record<number, string> = { 1: '', 2: 'max-sm:hidden', 3: 'max-lg:hidden' }
const hideOf = (c: { priority?: 1 | 2 | 3; phoneOnly?: boolean }) => (c.phoneOnly ? 'sm:hidden' : HIDE[c.priority ?? 1])

/** A value for a spreadsheet: quoted when needed, and never read as a formula. */
export function csvCell(text: string): string {
  const safe = /^[=+\-@\t\r]/.test(text) && !/^-?[\d,.]+$/.test(text) ? `'${text}` : text
  return /[",\n\r]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe
}

const KEY = 'autoca.columns.'
function savedColumns(id: string): Record<string, boolean> {
  try {
    const read = JSON.parse(localStorage.getItem(KEY + id) ?? '{}') as unknown
    return read && typeof read === 'object' ? (read as Record<string, boolean>) : {}
  } catch {
    return {}
  }
}

export function GridTable<T>({
  id,
  caption,
  section,
  columns,
  rows: given,
  rowKey,
  rowName,
  onOpen,
  selected,
  onSelect,
  actions,
  toolbar,
  tabs,
  before,
  empty,
  resetKey = '',
  rowClassName,
  exportName,
  editing,
  detail,
  canSelect,
  loading,
  defaultSort,
  selectedKey,
  footer,
  server,
  compact,
  reveal,
  instead,
  unsorted,
  whole,
}: {
  /** Names this table, so its chosen columns are remembered on this computer. */
  id: string
  caption: string
  section: PageSection
  columns: GridColumn<T>[]
  rows: readonly T[] | undefined
  rowKey: (row: T) => string
  /** What a row is called in "Select …" for a screen reader. */
  rowName?: (row: T) => string
  onOpen?: (row: T) => void
  selected?: ReadonlySet<string>
  onSelect?: (keys: Set<string>) => void
  /** The buttons or menu at the end of a row. */
  actions?: (row: T) => ReactNode
  /** What goes at the left of the bar above the table: a search box, an Add button. Given the rows that match the column searches,
   *  for a button that acts on "all of them": it must never reach a row the person has searched away. */
  toolbar?: ReactNode | ((matching: T[], narrowed: boolean) => ReactNode)
  /** What goes under the table: the tabs with their counts. */
  tabs?: ReactNode
  /** Rows above the data, e.g. files being read. Given the number of columns, to span them. */
  before?: (span: number) => ReactNode
  /** What to say when there are no rows at all. */
  empty?: ReactNode
  /** What the list is of: when it changes the list goes back to page 1. */
  resetKey?: string
  rowClassName?: (row: T) => string | undefined
  /** The name of the downloaded file, without ".csv". No name, no download. */
  exportName?: string
  /** A row drawn by the caller in place of its cells, while it is being changed. */
  editing?: (row: T, span: number) => ReactNode | undefined
  /** What opens under a row. Nothing for a row that is shut. */
  detail?: (row: T) => ReactNode | undefined
  /** Which rows may be ticked. Default: all of them. */
  canSelect?: (row: T) => boolean
  loading?: boolean
  defaultSort?: { key: string; dir: 'asc' | 'desc' }
  /** The row that is open or chosen. */
  selectedKey?: string | null
  /** The foot of the table, drawn by the caller, in place of column totals. */
  footer?: ReactNode
  server?: ServerPages
  /** Only the table, for a short summary or a list inside another: no searches, menus or row numbers, and pages only when needed. */
  compact?: boolean
  /** Turn to the page that holds this row, e.g. one opened from a link. */
  reveal?: string | null
  /** Shown in place of the table when there are no rows at all. */
  instead?: ReactNode
  /** The order means something (people by name, never by how much they did), so the headings do not sort. */
  unsorted?: boolean
  /** One thing seen all at once (the lines of a voucher, a short summary): never split into pages, whatever size was chosen. */
  whole?: boolean
}) {
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(defaultSort ? { key: defaultSort.key, dir: defaultSort.dir === 'asc' ? 1 : -1 } : null)
  const rows = useMemo(() => given ?? [], [given])
  // One page from the server is the whole list, and works like any other.
  const remote = server && server.pages > 1 ? server : undefined
  const plain = compact || !!remote
  const sortable = !remote && !unsorted
  const [find, setFind] = useState<Record<string, string>>({})
  const [chosen, setChosen] = useState(() => savedColumns(id))
  const size = usePageSize(section)
  const body = useRef<HTMLTableSectionElement>(null)

  const shows = (c: GridColumn<T>) => c.optional === false || (chosen[c.key] ?? !c.hidden)
  const visible = columns.filter(shows)
  const textOf = (c: GridColumn<T>, row: T) => c.text?.(row) ?? String(c.value?.(row) ?? '')
  // A column that is switched off no longer narrows the list: nobody could see why rows were missing.
  const wanted = (plain ? [] : visible).map((c) => [c, (find[c.key] ?? '').trim().toLowerCase()] as const).filter(([, w]) => w)
  const wantedKey = wanted.map(([c, w]) => `${c.key}=${w}`).join('&')

  const matching = useMemo(() => {
    // Commas are put in or left out by whoever types an amount, so they do not count.
    const bare = (s: string) => s.toLowerCase().replaceAll(',', '')
    const kept = wanted.length ? rows.filter((row) => wanted.every(([c, w]) => bare(textOf(c, row)).includes(bare(w)))) : rows
    const by = sort && sortable && columns.find((c) => c.key === sort.key)
    if (!by || !by.value) return kept as T[]
    return [...kept].sort((a, b) => {
      const [x, y] = [by.value!(a), by.value!(b)]
      // Blanks go last whichever way it is sorted.
      const [noX, noY] = [x == null || x === '', y == null || y === '']
      if (noX || noY) return Number(noX) - Number(noY)
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'en', { numeric: true })) * sort!.dir
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, wantedKey, sort, sortable, columns])

  const local = usePaged(matching, `${resetKey}|${wantedKey}|${size}`, remote || whole ? Math.max(matching.length, 1) : size)
  const paged = remote
    ? {
        ...local,
        page: remote.page,
        pages: remote.pages,
        from: (remote.page - 1) * remote.size + 1,
        to: Math.min(remote.page * remote.size, remote.total),
        total: remote.total,
        paged: true,
        setPage: remote.setPage,
      }
    : local
  const at = reveal ? matching.findIndex((row) => rowKey(row) === reveal) : -1
  useEffect(() => {
    if (at >= 0) local.reveal(at)
    // Only when asked for another row, or when the rows first arrive: a person may then turn the page away from it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reveal, at >= 0])
  useFadeOnChange(body, paged.page)
  const span = visible.length + (compact ? 0 : 1) + (onSelect ? 1 : 0) + (actions ? 1 : 0)
  const picked = selected ?? new Set<string>()
  const pageKeys = paged.items.filter((row) => canSelect?.(row) ?? true).map(rowKey)
  const allPicked = pageKeys.length > 0 && pageKeys.every((k) => picked.has(k))
  const withTotals = matching.length > 0 && visible.some((c) => c.total)
  const searchable = !plain && columns.some((c) => c.value || c.text)

  /** Narrowing the list lets go of what was picked: a row that cannot be seen must not be deleted along with the ones that can. */
  function search(next: Record<string, string>) {
    setFind(next)
    if (picked.size) onSelect?.(new Set())
  }

  function choose(key: string, on: boolean) {
    const next = { ...chosen, [key]: on }
    setChosen(next)
    try {
      localStorage.setItem(KEY + id, JSON.stringify(next))
    } catch {
      // It still applies for this visit.
    }
  }

  function download() {
    const out = visible.filter((c) => !c.phoneOnly && (c.value || c.text))
    const lines = [out.map((c) => csvCell(c.header)), ...matching.map((row) => out.map((c) => csvCell(textOf(c, row))))]
    // The mark at the start is how Excel knows the file holds Indian scripts.
    void saveText(`${exportName}.csv`, `\uFEFF${lines.map((l) => l.join(',')).join('\r\n')}`, 'text/csv;charset=utf-8')
  }

  const bar = typeof toolbar === 'function' ? toolbar(matching, wanted.length > 0) : toolbar
  if (instead && !loading && given?.length === 0 && !remote) {
    return (
      <div className="grid gap-2">
        {bar}
        {instead}
      </div>
    )
  }

  return (
    <div className="grid gap-2 [&>*]:min-w-0">
      {compact ? (
        bar
      ) : (
      <div className="no-print flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">{bar}</div>
        <div className="flex flex-wrap items-center gap-2">
          {wanted.length > 0 && (
            <Button size="sm" variant="ghost" className="text-link" onClick={() => setFind({})}>
              <FilterX /> Clear column searches
            </Button>
          )}
          <Popover>
            <PopoverTrigger asChild>
              <Button size="sm" variant="outline">
                <Columns3 /> Columns
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="grid max-h-80 w-52 gap-1.5 overflow-y-auto p-3" aria-label="Columns to show">
              {columns.filter((c) => c.optional !== false && !c.phoneOnly).map((c) => (
                <Checkbox key={c.key} label={c.header} checked={shows(c)} onChange={(e) => choose(c.key, e.target.checked)} />
              ))}
            </PopoverContent>
          </Popover>
          {exportName && !remote && (
            <Button size="sm" variant="outline" disabled={matching.length === 0} onClick={download}>
              <Download /> Export
            </Button>
          )}
        </div>
      </div>
      )}

      <div role="region" aria-label={caption} aria-busy={loading || undefined} tabIndex={0} className="overflow-x-auto rounded-lg border bg-card">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">{loading ? `Loading ${caption}` : caption}</caption>
          <thead>
            <tr className="bg-table-head text-left text-xs text-table-head-foreground">
              {onSelect && (
                <th scope="col" className="w-9 border-r px-2 py-2 text-center">
                  <input
                    type="checkbox"
                    aria-label="Select all"
                    title="Every row on this page"
                    className="size-4 align-middle"
                    checked={allPicked}
                    onChange={() => onSelect(new Set(allPicked ? [...picked].filter((k) => !pageKeys.includes(k)) : [...picked, ...pageKeys]))}
                  />
                </th>
              )}
              {!compact && <th scope="col" className="w-12 whitespace-nowrap border-r px-2 py-2 text-right font-semibold max-sm:hidden">Sr no.</th>}
              {visible.map((c) => {
                const on = sortable && sort !== null && sort.key === c.key
                const Arrow = !on ? ChevronsUpDown : sort.dir === 1 ? ArrowUp : ArrowDown
                return (
                  <th
                    key={c.key}
                    scope="col"
                    aria-sort={c.value && sortable ? (on ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none') : undefined}
                    style={c.width ? { width: c.width } : undefined}
                    className={cn('whitespace-nowrap border-r px-2 py-2 font-semibold last:border-r-0', hideOf(c), c.sticky && 'sticky left-0 z-[2] bg-table-head', c.align === 'right' && 'text-right', c.align === 'center' && 'text-center')}
                  >
                    {c.value && sortable ? (
                      <button
                        type="button"
                        className={cn('inline-flex items-center gap-1 rounded-sm', c.align === 'right' && 'flex-row-reverse')}
                        onClick={() => setSort(!on ? { key: c.key, dir: 1 } : sort.dir === 1 ? { key: c.key, dir: -1 } : null)}
                      >
                        {c.header}
                        <Arrow className={cn('size-3', !on && 'opacity-50')} aria-hidden />
                      </button>
                    ) : (
                      c.header
                    )}
                  </th>
                )
              })}
              {actions && <th scope="col" className="w-12 px-2 py-2 text-center font-semibold">Actions</th>}
            </tr>
            {searchable && !loading && rows.length > 0 && (
              <tr className="no-print border-b bg-surface-2">
                {onSelect && <td className="border-r" />}
                <td className="border-r max-sm:hidden" />
                {visible.map((c) => (
                  <td key={c.key} className={cn('border-r p-1 last:border-r-0', hideOf(c), c.sticky && 'sticky left-0 z-[2] bg-surface-2')}>
                    {(c.value || c.text) && (
                      <input
                        aria-label={`Search ${c.header}`}
                        placeholder="Search"
                        autoComplete="off"
                        value={find[c.key] ?? ''}
                        onChange={(e) => search({ ...find, [c.key]: e.target.value })}
                        className={cn(
                          'h-7 w-full min-w-16 rounded-sm border border-border-strong bg-background px-1.5 text-xs placeholder:text-muted-foreground focus:border-ring focus:outline-none',
                          c.align === 'right' && 'text-right',
                        )}
                      />
                    )}
                  </td>
                ))}
                {actions && <td />}
              </tr>
            )}
          </thead>
          <tbody ref={body}>
            {before?.(span)}
            {loading &&
              Array.from({ length: 5 }, (_, i) => (
                <tr key={`wait-${i}`} className="h-(--row-h) border-b last:border-b-0" aria-hidden>
                  {!compact && <td className="border-r max-sm:hidden" />}
                  {onSelect && <td className="border-r" />}
                  {visible.map((c) => (
                    <td key={c.key} className={cn('border-r px-2 py-1.5 last:border-r-0', hideOf(c))}>
                      <div className={cn('skeleton h-3', c.align === 'right' ? 'ml-auto w-16' : 'w-3/4')} />
                    </td>
                  ))}
                  {actions && <td />}
                </tr>
              ))}
            {!loading && paged.items.map((row, n) => {
              const key = rowKey(row)
              const changing = editing?.(row, span)
              if (changing) return <Fragment key={key}>{changing}</Fragment>
              const under = detail?.(row)
              const marked = picked.has(key) || selectedKey === key
              return (
                <Fragment key={key}>
                <tr
                  aria-selected={selectedKey !== undefined ? selectedKey === key : undefined}
                  className={cn('h-(--row-h) border-b last:border-b-0', marked ? 'bg-hover' : n % 2 ? 'bg-surface-2' : 'bg-card', onOpen && 'cursor-pointer focus-visible:outline-offset-[-2px]', 'hover:bg-hover', rowClassName?.(row))}
                  onClick={
                    onOpen
                      ? (e) => {
                          // A link, button or box inside the row does its own job; only a click on the row itself opens it.
                          if (!(e.target as HTMLElement).closest('a, button, input, label, select, textarea')) onOpen(row)
                        }
                      : undefined
                  }
                  // A row that opens in place has its own button for that, so the row itself is not a second stop for the keyboard.
                  tabIndex={onOpen && !detail ? 0 : undefined}
                  onKeyDown={
                    onOpen
                      ? (e) => {
                          if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return
                          e.preventDefault()
                          onOpen(row)
                        }
                      : undefined
                  }
                >
                  {onSelect && (
                    <td className="border-r px-2 text-center" onClick={(e) => e.stopPropagation()}>
                      {(canSelect?.(row) ?? true) && <input
                        type="checkbox"
                        className="size-4 align-middle"
                        aria-label={`Select ${rowName?.(row) ?? `row ${paged.from + n}`}`}
                        checked={picked.has(key)}
                        onChange={() => onSelect(new Set(picked.has(key) ? [...picked].filter((k) => k !== key) : [...picked, key]))}
                      />}
                    </td>
                  )}
                  {!compact && <td className="num border-r px-2 text-right text-muted-foreground max-sm:hidden">{paged.from + n}</td>}
                  {visible.map((c) => (
                    <td key={c.key} className={cn('border-r px-2 py-1.5 last:border-r-0', hideOf(c), c.sticky && 'sticky left-0 z-[1] bg-inherit', c.align === 'right' && 'num whitespace-nowrap text-right', c.align === 'center' && 'text-center', c.className)}>
                      {c.cell ? c.cell(row) : textOf(c, row) || '—'}
                    </td>
                  ))}
                  {actions && (
                    <td className="px-1 text-center" onClick={(e) => e.stopPropagation()}>
                      {actions(row)}
                    </td>
                  )}
                </tr>
                {under && (
                  <tr className="border-b bg-surface-2 last:border-b-0">
                    <td colSpan={span} className="max-w-0 overflow-hidden p-0">{under}</td>
                  </tr>
                )}
                </Fragment>
              )
            })}
            {!loading && matching.length === 0 && (
              <tr>
                <td colSpan={span} className="px-3 py-8 text-center text-muted-foreground">
                  {wanted.length ? (
                    <>
                      Nothing matches.{' '}
                      <button type="button" className="underline" onClick={() => setFind({})}>Clear the column searches</button>
                    </>
                  ) : (
                    (empty ?? 'Nothing here yet.')
                  )}
                </td>
              </tr>
            )}
          </tbody>
          {footer && !loading && <tfoot className="border-t-2 border-foreground bg-surface-2 font-semibold">{footer}</tfoot>}
          {!footer && withTotals && (
            <tfoot>
              <tr className="border-t-2 bg-surface-2 font-semibold">
                {onSelect && <td className="border-r" />}
                {!compact && <td className="border-r max-sm:hidden" />}
                {visible.map((c, i) => (
                  <td key={c.key} className={cn('border-r px-2 py-2 last:border-r-0', hideOf(c), c.sticky && 'sticky left-0 z-[1] bg-surface-2', c.align === 'right' && 'num whitespace-nowrap text-right')}>
                    {c.total ? c.total(matching) : i === 0 ? 'Total' : null}
                  </td>
                ))}
                {actions && <td />}
              </tr>
            </tfoot>
          )}
        </table>
      </div>

      {compact ? (
        <Pager paged={paged} label={caption} className="flex flex-wrap items-center justify-between gap-3 text-sm" />
      ) : (
      <div className="no-print flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          {tabs}
          <label className="inline-flex items-center gap-2 text-muted-foreground">
            Rows
            <Select aria-label="Rows per page" className="h-8 w-20" value={size} onChange={(e) => {
                setSectionPageSize(section, Number(e.target.value))
                // The page it was on may not exist with more rows to a page.
                server?.setPage(1)
              }}>
              {SIZE_CHOICES.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </Select>
          </label>
        </div>
        {paged.paged ? (
          <Pager paged={paged} label={caption} className="flex flex-wrap items-center gap-3 text-sm" />
        ) : (
          <span className="num text-muted-foreground">{matching.length ? `Showing 1–${matching.length} of ${matching.length}` : 'Showing 0 of 0'}</span>
        )}
      </div>
      )}
    </div>
  )
}
