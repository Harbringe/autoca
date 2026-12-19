// Everything already posted for a client, in every financial year: the entries the books are made
// of. The other review tabs are the work still waiting; this one is the work that has been done.

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import { journal } from '@/api/queries/books'
import type { JournalEntry } from '@/api/types'
import { Money } from '@/components/ca/Money'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Button } from '@/components/ui/button'
import { Collapse, useClosing } from '@/components/ui/collapse'
import { formatDate, formatPaise, plural } from '@/lib/format'
import { cn } from '@/lib/utils'
import { StageNav, STAGES } from './StageNav'

/** The ledgers on each side of an entry, as one comma-separated string per side. */
export function particulars(entry: JournalEntry): { debit: string; credit: string } {
  const names = (side: 'DR' | 'CR') => [...new Set(entry.lines.filter((l) => l.direction === side).map((l) => l.ledger_name))].join(', ')
  return { debit: names('DR'), credit: names('CR') }
}

export function PostedEntries({ clientId }: { clientId: string }) {
  const entries = useQuery(journal(clientId))
  const [year, setYear] = useState('')
  const [text, setText] = useState('')
  const [openId, setOpenId] = useState<string | null>(null)
  const closing = useClosing(openId)

  const years = useMemo(() => {
    const seen = new Map<number, string>()
    for (const e of entries.data ?? []) seen.set(e.financial_year, e.fy_label)
    return [...seen.entries()].sort((a, b) => b[0] - a[0])
  }, [entries.data])

  const q = text.trim().toLowerCase()
  const rows = useMemo(
    () =>
      (entries.data ?? [])
        .filter((e) => !year || String(e.financial_year) === year)
        .filter((e) => {
          if (!q) return true
          const { debit, credit } = particulars(e)
          return [e.narration, debit, credit, `${e.voucher_type} ${e.entry_no}`, e.voucher_number ?? '', e.tally_number ?? ''].some((v) => v.toLowerCase().includes(q))
        })
        .sort((a, b) => b.entry_date.localeCompare(a.entry_date) || b.entry_no - a.entry_no),
    [entries.data, year, q],
  )
  const toggle = (id: string) => setOpenId(openId === id ? null : id)
  const totalOf = (e: JournalEntry) => e.lines.reduce((sum, l) => sum + (l.direction === 'DR' ? l.amount_paise : 0), 0)
  const columns: GridColumn<JournalEntry>[] = [
    { key: 'date', header: 'Date', className: 'whitespace-nowrap', value: (e) => e.entry_date, text: (e) => formatDate(e.entry_date) },
    {
      key: 'narration',
      header: 'Narration',
      optional: false,
      className: 'w-full max-w-0',
      value: (e) => e.narration,
      text: (e) => [e.narration, e.marker_display].filter(Boolean).join(' '),
      cell: (e) => (
        <button type="button" aria-expanded={openId === e.id} aria-controls={`entry-${e.id}`} onClick={() => toggle(e.id)} className="flex w-full min-w-0 items-center gap-2 text-left" title={e.narration}>
          <ChevronRight aria-hidden className={cn('size-3.5 shrink-0 text-muted-foreground transition-transform duration-200', openId === e.id && 'rotate-90')} />
          <span className="truncate">{e.narration}</span>
          {e.marker_display && <Badge>{e.marker_display}</Badge>}
        </button>
      ),
    },
    { key: 'debit', header: 'Debit', priority: 3, className: 'max-w-48 truncate', value: (e) => particulars(e).debit },
    { key: 'credit', header: 'Credit', priority: 3, className: 'max-w-48 truncate', value: (e) => particulars(e).credit },
    { key: 'type', header: 'Voucher', priority: 2, className: 'whitespace-nowrap text-muted-foreground', value: (e) => `${e.voucher_type} · ${e.voucher_number || e.entry_no}${e.tally_number ? ` (Tally ${e.tally_number})` : ''}` },
    { key: 'fy', header: 'Year', priority: 3, className: 'whitespace-nowrap', value: (e) => `FY ${e.fy_label}` },
    { key: 'amount', header: 'Amount', align: 'right', value: totalOf, text: (e) => formatPaise(totalOf(e), { symbol: false }), cell: (e) => <Money display={e.total_display} /> },
  ]

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <StageNav clientId={clientId} active="posted" />
      </div>
      <p className="text-sm text-muted-foreground">{STAGES.find((s) => s.stage === 'posted')?.hint}</p>

      {entries.isPending ? (
        <Spinner />
      ) : entries.error ? (
        <ErrorState error={entries.error} retry={() => void entries.refetch()} />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <Input
              aria-label="Search posted entries"
              className="max-w-sm"
              placeholder="Search narration, ledger or voucher number"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            <Select aria-label="Financial year" className="w-auto" value={year} onChange={(e) => setYear(e.target.value)}>
              <option value="">All years</option>
              {years.map(([fy, label]) => (
                <option key={fy} value={fy}>
                  FY {label}
                </option>
              ))}
            </Select>
            <span className="text-sm text-muted-foreground">{plural(rows.length, 'entry', 'entries')}</span>
          </div>
          {rows.length === 0 ? (
            <EmptyState title={q || year ? 'No posted entries match' : 'Nothing has been posted yet'}>
              {q || year ? (
                'Try another year or a different search.'
              ) : (
                <>
                  Rows placed in a ledger appear here once they are posted from{' '}
                  <Link to="/clients/$clientId/review" params={{ clientId }} search={{ stage: 'pending_approval' }} className="underline">
                    Ready to post
                  </Link>
                  .
                </>
              )}
            </EmptyState>
          ) : (
            <GridTable
              id="posted-entries"
              section="daybook"
              caption="Posted entries, newest first"
              exportName="Posted entries"
              columns={columns}
              rows={rows}
              rowKey={(e) => e.id}
              resetKey={`${year}|${q}`}
              selectedKey={openId}
              onOpen={(e) => toggle(e.id)}
              detail={(e) => {
                const isOpen = e.id === openId
                if (!isOpen && closing !== e.id) return undefined
                const { debit, credit } = particulars(e)
                return (
                  <div id={`entry-${e.id}`}>
                          <Collapse open={isOpen}>
                            <div className="grid gap-4 px-5 pb-5 pt-1">
                              <div>
                                <div className="mb-1.5 text-[13px] text-muted-foreground">The entry</div>
                                <div className="divide-y divide-border-strong rounded-lg border border-border-strong px-4 text-sm">
                                  {e.lines.map((l) => (
                                    <div key={l.id} className="flex items-center justify-between gap-3 py-2.5">
                                      <span>
                                        <em className="mr-1.5 not-italic text-muted-foreground">{l.direction === 'DR' ? 'Dr' : 'Cr'}</em>
                                        {l.ledger_name}
                                      </span>
                                      <span className="num">
                                        <Money display={l.amount_display} />
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              </div>
                              <p className="text-sm text-muted-foreground">
                                This entry is in the books ({debit} to {credit}). Until they are signed off you can still correct or remove it in the Day Book.
                              </p>
                              <div>
                                <Button asChild variant="outline" className="rounded-lg dark:border-border-strong dark:bg-background">
                                  <Link to="/clients/$clientId/daybook" params={{ clientId }}>
                                    Open in Day Book
                                  </Link>
                                </Button>
                              </div>
                            </div>
                          </Collapse>
                        </div>
                )
              }}
            />
          )}
        </>
      )}
    </div>
  )
}
