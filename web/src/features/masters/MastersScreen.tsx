// Masters: the client's chart of accounts, its parties, and the rules that place rows.
//
// Ledgers are listed under Tally's primary groups, because that is how a CA reads a chart.
// Ledgers the assistant proposed wait at the top for a senior CA: accept (with the exact Tally
// name), merge into one that exists, or reject. Parties carry the GSTIN and TDS defaults.
// Rules are mostly learned from decisions in Review; they can be switched off or written by hand.

import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronRight, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { toast } from '@/lib/toast'
import { raw } from '@/api/client'
import { isApiError, messageOf } from '@/api/errors'
import { journal, ledgerRows, ledgers as ledgersQuery, parties as partiesQuery, rules as rulesQuery } from '@/api/queries/books'
import { clientDetail, useInvalidateClient, V1 } from '@/api/queries/clients'
import { GROUP_LABEL, LEDGER_GROUPS, TDS_SECTIONS, type JournalEntry, type LedgerAccount, type Party, type Rule, type RuleEvidence } from '@/api/types'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Collapse, Reveal, useClosing } from '@/components/ui/collapse'
import { GlideChips } from '@/components/ui/glide-chips'
import { Switch } from '@/components/ui/switch'
import { Checkbox, Select } from '@/components/ui/controls'
import { Money } from '@/components/ca/Money'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { GstinCheckPanel } from '@/features/gst/GstinCheck'
import { SameCard } from '@/features/duplicates/SameCard'
import { PartiesFound } from '@/features/statements/PartiesFound'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { formatDate, formatPaise, fyLabel, plural } from '@/lib/format'
import { NCE_LINES } from '@/lib/nce'
import { summariseRows } from '@/lib/ledgerRows'
import { TidyNames, proposals } from './TidyNames'
import { ProposedLedgers } from './ProposedLedgers'
import { useFy } from '@/features/shell/useFy'
import { cn } from '@/lib/utils'
import { useSession } from '@/session/session'
import { initials } from '@/features/clients/clientsView'

/**
 * Puts what the server just answered into a cached list at once, so a save shows on screen without waiting for the whole
 * client's data to be fetched again. The refetch still follows, in the background, to catch anything else that changed.
 */
function upsertInCache<T extends { id: string }>(queryClient: QueryClient, key: readonly unknown[], item: T) {
  queryClient.setQueryData<T[]>(key, (rows) => (rows ? (rows.some((r) => r.id === item.id) ? rows.map((r) => (r.id === item.id ? item : r)) : [...rows, item]) : rows))
}

const LEDGER_GROUP_LABEL = new Map<string, string>(LEDGER_GROUPS)

/** The Dr or Cr total a voucher puts on one ledger, as money, or a dash. */
function sideOf(entry: JournalEntry, ledgerId: string, side: 'DR' | 'CR') {
  const paise = entry.lines.filter((l) => l.ledger_account === ledgerId && l.direction === side).reduce((sum, l) => sum + l.amount_paise, 0)
  return paise > 0 ? <Money paise={paise} /> : <span className="text-faint" aria-hidden>–</span>
}

export type MasterTab = 'ledgers' | 'parties' | 'rules'

export function MastersScreen({ clientId, tab, ledgerId }: { clientId: string; tab: MasterTab; ledgerId?: string }) {
  const partyList = useQuery({ ...partiesQuery(clientId), enabled: tab !== 'ledgers' })
  const ruleList = useQuery({ ...rulesQuery(clientId), enabled: tab !== 'ledgers' })
  const tabs: { tab: Exclude<MasterTab, 'ledgers'>; label: string; count?: number }[] = [
    { tab: 'parties', label: 'Parties', count: partyList.data?.length },
    { tab: 'rules', label: 'Rules', count: ruleList.data?.length },
  ]
  // Ledgers is a tab of Bookkeeping in its own right; Parties and Rules share the "Parties & rules" tab.
  return (
    <div className="grid gap-4">
      {tab !== 'ledgers' && (
        <nav aria-label="Parties and rules" className="flex w-fit gap-1 rounded-lg bg-muted p-1">
          {tabs.map((t) => (
            <Link
              key={t.tab}
              to="/clients/$clientId/masters"
              params={{ clientId }}
              search={{ tab: t.tab }}
              aria-current={tab === t.tab ? 'page' : undefined}
              className={cn('rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground transition-[background-color,color,box-shadow] duration-200 max-lg:py-3', tab === t.tab && 'bg-card text-foreground shadow-xs')}
            >
              {t.label}
              {t.count !== undefined && <span className="num ml-1.5 text-xs text-muted-foreground">{t.count}</span>}
            </Link>
          ))}
        </nav>
      )}
      <div key={tab} className={tab === 'ledgers' ? undefined : 'page-in'}>
        {tab === 'ledgers' && <div className="grid gap-4"><SameCard clientId={clientId} kind="ledger" /><Ledgers clientId={clientId} openLedger={ledgerId} /></div>}
        {tab === 'parties' && <div className="grid gap-4"><SameCard clientId={clientId} kind="party" /><Parties clientId={clientId} /></div>}
        {tab === 'rules' && <Rules clientId={clientId} />}
      </div>
    </div>
  )
}

// --- Ledgers ------------------------------------------------------------------------------------

function Ledgers({ clientId, openLedger }: { clientId: string; openLedger?: string }) {
  const { can } = useSession()
  const queryClient = useQueryClient()
  const { fy, setFy } = useFy()
  const client = useQuery(clientDetail(clientId))
  const all = useQuery(ledgersQuery(clientId))
  const entries = useQuery(journal(clientId))
  const invalidate = useInvalidateClient(clientId)
  const [editing, setEditing] = useState<LedgerAccount | 'new' | null>(null)
  const [deciding, setDeciding] = useState<LedgerAccount | null>(null)
  const [merging, setMerging] = useState<LedgerAccount | null>(null)
  const [showInactive, setShowInactive] = useState(false)
  const [selectedLedger, setSelectedLedger] = useState<string | null>(openLedger ?? null)
  const [entrySearch, setEntrySearch] = useState('')
  const closingId = useClosing(selectedLedger)
  const [removing, setRemoving] = useState<Set<string>>(new Set())
  const detailId = selectedLedger ?? closingId
  // Rows placed in the open ledger, in every year and posted or not: the ledger list counts these,
  // while the entries below are only what has been posted, in the year on screen.
  const placed = useQuery({ ...ledgerRows(clientId, detailId ?? ''), enabled: !!detailId && can('transaction.view') })

  // Arriving from a report line: open that ledger.
  useEffect(() => {
    if (openLedger) setSelectedLedger(openLedger)
  }, [openLedger])
  // Its entries are drawn once the list has turned to its page, so they are brought into view when they appear, and only that once.
  const shownOnce = useRef<string | null>(null)
  const showOnce = (el: HTMLDivElement | null) => {
    if (!el || !openLedger || detailId !== openLedger || shownOnce.current === openLedger) return
    shownOnce.current = openLedger
    el.scrollIntoView?.({ block: 'start' })
  }

  if (all.isPending || entries.isPending) return <Spinner />
  if (all.error) return <ErrorState error={all.error} retry={() => void all.refetch()} />
  if (entries.error) return <ErrorState error={entries.error} retry={() => void entries.refetch()} />

  const proposed = all.data.filter((l) => l.status === 'PROPOSED' || l.awaiting_look)
  const active = all.data.filter((l) => l.status === 'ACTIVE' && (showInactive || l.is_active))
  const mayDecide = can('journal.approve') && !!client.data?.can_sign_off
  const manage = can('ledger.manage')
  const ledgerEntries = (entries.data ?? []).filter((entry) => entry.financial_year === fy)
  const entryStats = new Map<string, { count: number; debit: number; credit: number }>()
  for (const entry of ledgerEntries) {
    const seen = new Set<string>()
    for (const line of entry.lines) {
      const stats = entryStats.get(line.ledger_account) ?? { count: 0, debit: 0, credit: 0 }
      if (!seen.has(line.ledger_account)) {
        stats.count += 1
        seen.add(line.ledger_account)
      }
      if (line.direction === 'DR') stats.debit += line.amount_paise
      else stats.credit += line.amount_paise
      entryStats.set(line.ledger_account, stats)
    }
  }
  const grouped = LEDGER_GROUPS.flatMap(([group]) => active.filter((l) => l.group === group))
  const selected = all.data.find((ledger) => ledger.id === detailId) ?? null
  const q = entrySearch.trim().toLowerCase()
  const selectedEntries = selected
    ? ledgerEntries.filter((entry) => entry.lines.some((line) => line.ledger_account === selected.id) &&
        (!q || entry.narration.toLowerCase().includes(q) || String(entry.entry_no).includes(q)))
        .sort((a, b) => b.entry_date.localeCompare(a.entry_date) || b.entry_no - a.entry_no)
    : []
  const rowSummary = placed.data ? summariseRows(placed.data) : null
  const hasEntries = !!selected && ledgerEntries.some((entry) => entry.lines.some((line) => line.ledger_account === selected.id))
  const placedRows = (placed.data ?? []).filter(
    (r) => !q || r.narration.toLowerCase().includes(q) || r.book_narration.toLowerCase().includes(q) || r.counterparty.toLowerCase().includes(q),
  )

  const statsOf = (l: LedgerAccount) => entryStats.get(l.id) ?? { count: 0, debit: 0, credit: 0 }
  const groupName = (l: LedgerAccount) => LEDGER_GROUP_LABEL.get(l.group ?? '') ?? l.group ?? 'Other'
  const toggle = (id: string) => setSelectedLedger(selectedLedger === id ? null : id)
  const figure = (paise: number) => (paise ? formatPaise(paise, { symbol: false }) : '')
  const columns: GridColumn<LedgerAccount>[] = [
    {
      key: 'name',
      header: 'Ledger',
      optional: false,
      className: 'w-full',
      value: (l) => l.name,
      cell: (l) => (
        <>
          <button type="button" onClick={() => toggle(l.id)} aria-expanded={selectedLedger === l.id} className="inline-flex items-center gap-2 rounded-sm text-left font-medium text-heading">
            <ChevronRight aria-hidden className={cn('size-3.5 shrink-0 text-muted-foreground transition-transform duration-200', selectedLedger === l.id && 'rotate-90')} />
            {l.name}
          </button>
          {!l.is_active && <Badge className="ml-2">Inactive</Badge>}
          <span className="block pl-[22px] text-xs text-muted-foreground sm:hidden">{groupName(l)}</span>
        </>
      ),
    },
    { key: 'group', header: 'Group', priority: 2, className: 'whitespace-nowrap text-muted-foreground', value: groupName },
    { key: 'placed', header: 'Rows placed (all years)', align: 'right', priority: 2, value: (l) => l.row_count },
    { key: 'entries', header: `FY ${fyLabel(fy)} entries`, align: 'right', value: (l) => statsOf(l).count },
    { key: 'debit', header: `FY ${fyLabel(fy)} debit ₹`, align: 'right', priority: 3, value: (l) => statsOf(l).debit, text: (l) => figure(statsOf(l).debit) },
    { key: 'credit', header: `FY ${fyLabel(fy)} credit ₹`, align: 'right', priority: 3, value: (l) => statsOf(l).credit, text: (l) => figure(statsOf(l).credit) },
  ]
  // Every ledger shows both buttons; the ones that cannot be used say why.
  const ledgerActions = (l: LedgerAccount) => {
    const isBank = l.group === 'BANK'
    const editReason = isBank ? 'This is the bank account’s own ledger; it is changed from the bank account.' : undefined
    const deleteReason = isBank
      ? 'The bank account’s ledger cannot be deleted.'
      : l.row_count > 0
        ? `${plural(l.row_count, 'row')} placed here, so it cannot be deleted. Edit it and untick Active instead.`
        : statsOf(l).count > 0
          ? 'It has posted entries, so it cannot be deleted. Edit it and untick Active instead.'
          : undefined
    return (
      <span className="inline-flex justify-end gap-1">
        <span title={editReason}>
          <Button size="sm" variant="ghost" onClick={() => setEditing(l)} disabled={!!editReason} aria-label={`Edit ${l.name}`}>
            Edit
          </Button>
        </span>
        <span title={deleteReason}>
          <Button size="sm" variant="ghost" onClick={() => void remove(l)} disabled={!!deleteReason} loading={removing.has(l.id)} aria-label={`Delete ${l.name}`}>
            <Trash2 />
          </Button>
        </span>
      </span>
    )
  }

  // Deleting waits for the server: the row dims and its button spins, then the row leaves. If the server refuses, the row simply
  // wakes up again with the reason shown.
  async function remove(l: LedgerAccount) {
    setRemoving((ids) => new Set(ids).add(l.id))
    try {
      await raw.delete(`${V1}/clients/${clientId}/ledgers/${l.id}/`)
      queryClient.setQueryData<LedgerAccount[]>(ledgersQuery(clientId).queryKey, (rows) => rows?.filter((x) => x.id !== l.id))
      void invalidate()
      toast.success(`Ledger “${l.name}” deleted`)
    } catch (e) {
      toast.error(isApiError(e) && e.code === 'in_use' ? `“${l.name}” has posted entries, so it cannot be deleted. Edit it and untick Active instead.` : messageOf(e))
    } finally {
      setRemoving((ids) => {
        const next = new Set(ids)
        next.delete(l.id)
        return next
      })
    }
  }

  return (
    <div className="grid gap-4">
      {proposed.length > 0 && <ProposedLedgers clientId={clientId} proposed={proposed} mayDecide={mayDecide} onDecide={setDeciding} />}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted-foreground">
          {plural(active.length, 'ledger')}. Names must match the client’s Tally company exactly. Select a ledger to see its posted entries for FY {fyLabel(fy)}.
        </div>
        <div className="flex items-center gap-3">
          <Checkbox label="Show inactive" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
          {manage && (
            <Button onClick={() => setEditing('new')}>
              <Plus /> New ledger
            </Button>
          )}
        </div>
      </div>

      {grouped.length === 0 ? (
        <EmptyState title="No ledgers to show">Tick “Show inactive” or add a ledger.</EmptyState>
      ) : (
        <GridTable
          id="ledgers"
          section="ledgerList"
          caption="Ledgers by Tally group"
          exportName="Ledgers"
          columns={columns}
          rows={grouped}
          rowKey={(l) => l.id}
          onOpen={(l) => toggle(l.id)}
          selectedKey={selectedLedger}
          reveal={openLedger}
          rowClassName={(l) => (removing.has(l.id) ? 'pointer-events-none opacity-60 transition-opacity' : 'transition-opacity')}
          actions={manage ? ledgerActions : undefined}
          detail={(l) => {
            if (!selected || l.id !== detailId) return undefined
            const isOpen = selectedLedger === l.id
            return (
              <Collapse open={isOpen}>
                            <div id="ledger-detail" ref={showOnce} aria-label={`${selected.name} ledger details`} className="grid gap-5 px-5 py-6 sm:pl-10 sm:pr-6 [&>*]:min-w-0">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="text-xs font-medium text-muted-foreground">Ledger detail, FY {fyLabel(fy)}</div>
              <h2 className="mt-1 text-[15px] font-semibold text-heading">{selected.name}</h2>
              <p className="text-sm text-muted-foreground">{GROUP_LABEL[selected.group ?? ''] ?? selected.group} · {plural(selectedEntries.length, 'voucher')}</p>
            </div>
            <div className="flex items-center gap-2">
              {manage && selected.group !== 'BANK' && <Button size="sm" variant="outline" onClick={() => setEditing(selected)}>Edit ledger</Button>}
              {mayDecide && selected.is_party_account && !hasEntries && rowSummary?.posted === 0 && (
                <Button size="sm" variant="outline" onClick={() => setMerging(selected)}>Merge into another…</Button>
              )}
              <Link to="/clients/$clientId/print" params={{ clientId }} search={{ ledger: selected.id }} className="inline-flex h-8 items-center rounded-md border px-3 text-sm hover:bg-hover">Print statement</Link>
              <Button size="sm" variant="ghost" onClick={() => setSelectedLedger(null)}>Close</Button>
            </div>
          </div>
          <div className="grid max-w-xl gap-3 sm:grid-cols-2">
            <Card className="p-3"><div className="text-xs text-muted-foreground">Debits in FY {fyLabel(fy)}</div><Money paise={entryStats.get(selected.id)?.debit ?? 0} /></Card>
            <Card className="p-3"><div className="text-xs text-muted-foreground">Credits in FY {fyLabel(fy)}</div><Money paise={entryStats.get(selected.id)?.credit ?? 0} /></Card>
          </div>
          {rowSummary && rowSummary.total > 0 && (
            <div className="grid gap-2 text-sm">
              <p>
                <span className="font-medium text-heading">{plural(rowSummary.total, 'row')} placed in this ledger</span>
                {' '}across all years: {rowSummary.posted} posted, {rowSummary.awaiting} not posted yet.
              </p>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Financial years that have rows in this ledger">
                {rowSummary.years.map((y) => (
                  <Button key={y.fy} size="sm" variant={y.fy === fy ? 'outline' : 'ghost'} aria-pressed={y.fy === fy} onClick={() => setFy(y.fy)}>
                    FY {fyLabel(y.fy)} · {plural(y.posted + y.awaiting, 'row')}
                  </Button>
                ))}
              </div>
            </div>
          )}
          {(hasEntries || (rowSummary?.total ?? 0) > 0) && (
            <Input aria-label="Search ledger entries" placeholder="Search narration or voucher number" value={entrySearch} onChange={(e) => setEntrySearch(e.target.value)} />
          )}
          {selectedEntries.length === 0 ? (
            // With nothing posted the tags on the placed rows say so; only a search that finds nothing needs words.
            q && hasEntries && <p className="py-5 text-center text-sm text-muted-foreground">No posted entries for this ledger in FY {fyLabel(fy)} match this search.</p>
          ) : (
            <GridTable
                  id="ledger-rows"
                  section="ledger"
                  compact
                  resetKey={`${selected.id}|${fy}|${q}`}
                  caption={`${selected.name}: posted entries`}
                  rows={selectedEntries}
                  rowKey={(entry) => entry.id}
                  columns={[
                    { key: 'date', header: 'Date', align: 'right', cell: (entry) => formatDate(entry.entry_date) },
                    { key: 'vch', header: 'Voucher', priority: 2, cell: (entry) => `${entry.voucher_type} · ${entry.voucher_number || entry.entry_no}` },
                    { key: 'narr', header: 'Narration', className: 'max-w-0 w-full truncate', cell: (entry) => <span title={entry.narration}>{entry.narration}</span> },
                    { key: 'dr', header: 'Debit', align: 'right', cell: (entry) => sideOf(entry, selected.id, 'DR') },
                    { key: 'cr', header: 'Credit', align: 'right', cell: (entry) => sideOf(entry, selected.id, 'CR') },
                  ]}
                />
          )}
          {rowSummary && rowSummary.total > 0 && (
            <div className="grid gap-2">
              <h3 className="text-sm font-semibold text-heading">Rows placed in this ledger, all years</h3>
              {placedRows.length === 0 ? (
                <p className="py-3 text-center text-sm text-muted-foreground">No placed rows match this search.</p>
              ) : (
                <GridTable
                  id="ledger-rows"
                  section="ledger"
                  compact
                  resetKey={`${selected.id}|${q}`}
                  caption={`${selected.name}: rows placed, all years`}
                  rows={placedRows}
                  rowKey={(r) => r.id}
                  columns={[
                    { key: 'date', header: 'Date', align: 'right', cell: (r) => formatDate(r.value_date) },
                    { key: 'fy', header: 'Year', priority: 2, cell: (r) => `FY ${fyLabel(r.financial_year)}` },
                    {
                      key: 'narr',
                      header: 'Narration',
                      className: 'max-w-0 w-full truncate',
                      cell: (r) => <span title={r.narration}>{r.book_narration || r.counterparty || r.narration}</span>,
                    },
                    { key: 'dr', header: 'Debit', align: 'right', cell: (r) => (r.is_debit ? <Money display={r.amount_display} /> : <span className="text-faint" aria-hidden>–</span>) },
                    { key: 'cr', header: 'Credit', align: 'right', cell: (r) => (!r.is_debit ? <Money display={r.amount_display} /> : <span className="text-faint" aria-hidden>–</span>) },
                    {
                      key: 'state',
                      header: 'In the books',
                      cell: (r) => (r.is_posted ? <Badge tone="success">Posted</Badge> : <Badge tone="warning">Not posted yet</Badge>),
                    },
                  ]}
                />
              )}
            </div>
          )}
                            </div>
                          </Collapse>
            )
          }}
        />
      )}

      {editing && <LedgerForm clientId={clientId} ledger={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
      {deciding && (
        <ProposalDecision clientId={clientId} proposal={deciding} existing={all.data.filter((l) => l.status === 'ACTIVE' && l.is_active)} onClose={() => setDeciding(null)} />
      )}
      {merging && (
        <MergePartyAccount
          clientId={clientId}
          ledger={merging}
          existing={all.data.filter((l) => l.status === 'ACTIVE' && l.is_active && l.is_party_account && l.group === merging.group && l.id !== merging.id)}
          onClose={(merged) => {
            setMerging(null)
            if (merged) setSelectedLedger(null)
          }}
        />
      )}
    </div>
  )
}

/** Two accounts that are one supplier: a bank's spelling opened as its own account beside the one in the books. */
export function MergePartyAccount({ clientId, ledger, existing, onClose }: { clientId: string; ledger: LedgerAccount; existing: LedgerAccount[]; onClose: (merged: boolean) => void }) {
  const invalidate = useInvalidateClient(clientId)
  const [into, setInto] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Names that start the same way first: the right one is nearly always a spelling of this one.
  const first = ledger.name.trim().split(/\s+/)[0]?.toLowerCase() ?? ''
  const choices = [...existing].sort((a, b) => Number(!a.name.toLowerCase().startsWith(first)) - Number(!b.name.toLowerCase().startsWith(first)) || a.name.localeCompare(b.name))
  const target = existing.find((l) => l.id === into)

  async function go() {
    setBusy(true)
    setError(null)
    try {
      await raw.post(`${V1}/clients/${clientId}/ledgers/${ledger.id}/merge/`, { into })
      toast.success(`Merged into ${target?.name ?? 'the other account'}`, { description: `Its rows moved across, and “${ledger.name}” is now a spelling of it.` })
      // Close first: the merged ledger is gone, and refreshing while its panel is open asks for its rows, which no longer exist.
      onClose(true)
      void invalidate()
      return
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose(false)}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>Merge {ledger.name}</DialogTitle>
          <DialogDescription>
            For an account that is another spelling of a {ledger.group === 'DEBTOR' ? 'customer' : 'supplier'} already in the books. Its rows move to the account
            you choose and this one is removed; the name is remembered, so the next statement finds the right account. Only an account with nothing posted can be merged.
          </DialogDescription>
        </DialogHeader>
        <Field label="Merge into">
          {(p) => (
            <Select {...p} value={into} onChange={(e) => setInto(e.target.value)}>
              <option value="">Choose an account…</option>
              {choices.map((l) => (
                <option key={l.id} value={l.id}>{l.name}</option>
              ))}
            </Select>
          )}
        </Field>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onClose(false)} disabled={busy}>Cancel</Button>
          <Button onClick={() => void go()} loading={busy} disabled={!into}>Merge</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function LedgerForm({ clientId, ledger, onClose }: { clientId: string; ledger: LedgerAccount | null; onClose: () => void }) {
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  const [name, setName] = useState(ledger?.name ?? '')
  const [group, setGroup] = useState<string>(ledger?.group || 'INDIRECT_EXPENSE')
  const [active, setActive] = useState(ledger?.is_active ?? true)
  const [line, setLine] = useState<string>(ledger?.nce_line ?? '')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  async function save() {
    setSaving(true)
    try {
      const body = { name: name.trim(), group, is_active: active, nce_line: line, expected_version: ledger?.version }
      const saved = ledger
        ? await raw.patch<LedgerAccount>(`${V1}/clients/${clientId}/ledgers/${ledger.id}/`, body)
        : await raw.post<LedgerAccount>(`${V1}/clients/${clientId}/ledgers/`, body)
      if (saved?.id) upsertInCache(queryClient, ledgersQuery(clientId).queryKey, saved)
      void invalidate()
      toast.success(ledger ? 'Ledger saved' : `Ledger “${body.name}” created`)
      onClose()
    } catch (e) {
      if (isApiError(e) && e.code === 'stale_edit') void queryClient.invalidateQueries({ queryKey: ledgersQuery(clientId).queryKey })
      setError(isApiError(e) ? (e.field('name') ?? e.field('group') ?? e.message) : messageOf(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !saving && onClose()}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{ledger ? `Edit ${ledger.name}` : 'New ledger'}</DialogTitle>
          <DialogDescription>Tally creates a new ledger for any name it does not recognise, so spell it exactly as in Tally.</DialogDescription>
        </DialogHeader>
        <Field label="Name" error={error ?? undefined}>
          {(p) => <Input {...p} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="Group (Tally primary group)">
          {(p) => (
            <Select {...p} value={group} onChange={(e) => setGroup(e.target.value)}>
              {LEDGER_GROUPS.map(([g, l]) => (
                <option key={g} value={g}>{l}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Line on the financial statements" hint="Leave on Automatic to place it by its group, its name and the sign of its balance each year. Choose a line to pin it.">
          {(p) => (
            <Select {...p} value={line} onChange={(e) => setLine(e.target.value)}>
              <option value="">Automatic</option>
              {NCE_LINES.map((g) => (
                <optgroup key={g.group} label={g.group}>
                  {g.lines.map(([code, label]) => (
                    <option key={code} value={code}>{label}</option>
                  ))}
                </optgroup>
              ))}
            </Select>
          )}
        </Field>
        {ledger && <Checkbox label="Active (offered when placing rows)" checked={active} onChange={(e) => setActive(e.target.checked)} />}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={saving}>Cancel</Button>
          <Button onClick={() => void save()} loading={saving} disabled={name.trim().length < 2}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function ProposalDecision({ clientId, proposal, existing, onClose }: { clientId: string; proposal: LedgerAccount; existing: LedgerAccount[]; onClose: () => void }) {
  const invalidate = useInvalidateClient(clientId)
  const [mode, setMode] = useState<'accept' | 'merge' | 'reject'>('accept')
  const [name, setName] = useState(proposal.name)
  const [group, setGroup] = useState<string>(proposal.group ?? 'INDIRECT_EXPENSE')
  const [into, setInto] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const base = `${V1}/clients/${clientId}/ledgers/${proposal.id}`

  async function go() {
    setBusy(true)
    setError(null)
    try {
      if (mode === 'accept') await raw.post(`${base}/accept/`, { name: name.trim(), group })
      if (mode === 'merge') await raw.post(`${base}/merge/`, { into })
      if (mode === 'reject') await raw.post(`${base}/reject/`)
      await invalidate()
      toast.success(mode === 'accept' ? 'Ledger kept' : mode === 'merge' ? 'Merged; its rows moved across' : 'Rejected; its rows are back in Review')
      onClose()
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>New ledger from the assistant: {proposal.name}</DialogTitle>
          <DialogDescription>{proposal.proposal_reason || 'Proposed by the assistant.'}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          {(['accept', 'merge', 'reject'] as const).filter((m) => m !== 'reject' || proposal.status === 'PROPOSED').map((m) => (
            <label key={m} className={cn('flex cursor-pointer gap-2 rounded-md border p-3 text-sm', mode === m && 'border-primary bg-hover')}>
              <input type="radio" name="decision" checked={mode === m} onChange={() => setMode(m)} className="mt-0.5" />
              <span>
                <span className="font-medium">{m === 'accept' ? 'Keep' : m === 'merge' ? 'Merge into an existing ledger' : 'Reject'}</span>
                <span className="block text-muted-foreground">
                  {m === 'accept'
                    ? 'Keep it in the chart, with the exact name used in Tally.'
                    : m === 'merge'
                      ? 'The client already has a ledger for this. Its rows move there.'
                      : `Not needed. ${plural(proposal.row_count, 'row')} suggested into it go back to Review.`}
                </span>
              </span>
            </label>
          ))}
        </div>
        {mode === 'accept' && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name in Tally">{(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
            <Field label="Group">
              {(p) => (
                <Select {...p} value={group} onChange={(e) => setGroup(e.target.value)}>
                  {LEDGER_GROUPS.map(([g, l]) => (
                    <option key={g} value={g}>{l}</option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
        )}
        {mode === 'merge' && (
          <Field label="Merge into">
            {(p) => (
              <Select {...p} value={into} onChange={(e) => setInto(e.target.value)}>
                <option value="">Choose a ledger…</option>
                {existing.map((l) => (
                  <option key={l.id} value={l.id}>{l.name} ({GROUP_LABEL[l.group ?? ''] ?? l.group})</option>
                ))}
              </Select>
            )}
          </Field>
        )}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant={mode === 'reject' ? 'destructive' : 'primary'} onClick={() => void go()} loading={busy} disabled={(mode === 'merge' && !into) || (mode === 'accept' && name.trim().length < 2)}>
            {mode === 'accept' ? 'Keep' : mode === 'merge' ? 'Merge' : 'Reject'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// --- Parties ------------------------------------------------------------------------------------

const PARTY_ROLES: [string, string][] = [
  ['VENDOR', 'Supplier'],
  ['CUSTOMER', 'Customer'],
  ['BOTH', 'Both supplier and customer'],
  ['OTHER', 'Other (lender, employee, related party)'],
]

type RoleFilter = 'all' | 'VENDOR' | 'CUSTOMER' | 'inactive'
const ROLE_FILTERS: [RoleFilter, string][] = [
  ['all', 'All'],
  ['VENDOR', 'Suppliers'],
  ['CUSTOMER', 'Customers'],
  ['inactive', 'Inactive'],
]

const DIRECTION_WORDS: Record<string, string> = { ANY: 'paid or received', DEBIT: 'money out', CREDIT: 'money in' }

/** A rule read as one sentence: "Payee is X, money out → place in Purchases". */
function RuleSentence({ rule }: { rule: Rule }) {
  return (
    <span>
      {MATCH_LABEL[rule.match_type ?? ''] ?? rule.match_type} <strong className="font-semibold text-heading">{rule.pattern}</strong>, {DIRECTION_WORDS[rule.direction ?? 'ANY']}{' '}
      <span aria-hidden className="text-muted-foreground">→</span> place in <strong className="font-semibold text-heading">{rule.ledger_name}</strong>
    </span>
  )
}

function Parties({ clientId }: { clientId: string }) {
  const { can } = useSession()
  const list = useQuery(partiesQuery(clientId))
  const rules = useQuery(rulesQuery(clientId))
  const [open, setOpen] = useState<string | null>(null)
  const closing = useClosing(open)
  const [adding, setAdding] = useState(false)
  const [tidying, setTidying] = useState(false)
  const [text, setText] = useState('')
  const [role, setRole] = useState<RoleFilter>('all')
  const manage = can('party.manage')
  const q = text.trim().toLowerCase()

  if (list.isPending) return <Spinner />
  if (list.error) return <ErrorState error={list.error} retry={() => void list.refetch()} />
  const shown = list.data.filter(
    (p) =>
      (!q || p.canonical_name.toLowerCase().includes(q) || (p.gstin ?? '').toLowerCase().includes(q)) &&
      (role === 'all' || (role === 'inactive' ? p.is_active === false : p.role === role)),
  )
  const rulesOf = (id: string) => (rules.data ?? []).filter((r) => r.party === id)
  const tidy = proposals(list.data).length
  const toggle = (id: string) => {
    setAdding(false)
    setOpen(open === id ? null : id)
  }
  const taxOf = (p: Party) => [p.tds_section && `TDS ${p.tds_section}`, p.rcm_default && 'RCM', p.msme && 'MSME'].filter((x): x is string => !!x)
  const columns: GridColumn<Party>[] = [
    {
      key: 'name',
      header: 'Party',
      optional: false,
      className: 'w-full',
      value: (p) => p.canonical_name,
      cell: (p) => (
        <span className="flex items-center gap-3">
          <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border bg-muted text-xs font-semibold text-muted-foreground max-sm:hidden">
            {initials(p.canonical_name)}
          </span>
          <span className="min-w-0">
            <span className="font-medium text-heading">{p.canonical_name}</span>
            {p.is_active === false && <Badge className="ml-2">Inactive</Badge>}
          </span>
        </span>
      ),
    },
    { key: 'gstin', header: 'GSTIN', priority: 2, value: (p) => p.gstin, text: (p) => p.gstin || 'No GSTIN', cell: (p) => <span className={cn('num whitespace-nowrap', !p.gstin && 'text-muted-foreground')}>{p.gstin || 'No GSTIN'}</span> },
    { key: 'role', header: 'Role', priority: 2, value: (p) => p.role_display },
    {
      key: 'tax',
      header: 'Tax defaults',
      priority: 3,
      text: (p) => taxOf(p).join(', '),
      cell: (p) => (taxOf(p).length ? <span className="flex flex-wrap gap-1.5">{taxOf(p).map((t) => <Badge key={t}>{t}</Badge>)}</span> : <span className="text-faint">—</span>),
    },
    { key: 'rules', header: 'Rules', align: 'right', priority: 2, value: (p) => (rules.isPending ? null : rulesOf(p.id).length), text: (p) => (rules.isPending ? '…' : String(rulesOf(p.id).length)) },
  ]

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <Input aria-label="Search parties" placeholder="Search by name or GSTIN" className="w-72 max-w-full" value={text} onChange={(e) => setText(e.target.value)} />
          <GlideChips label="Role" value={role} onChange={setRole} options={ROLE_FILTERS.map(([value, label]) => ({ value, label }))} />
        </div>
        {manage && (
          <div className="flex gap-2">
            {tidy > 0 && (
              <Button variant="outline" onClick={() => setTidying(true)}>
                Tidy names ({tidy})
              </Button>
            )}
            <Button
              onClick={() => {
                setOpen(null)
                setAdding(true)
              }}
            >
              <Plus /> New party
            </Button>
          </div>
        )}
      </div>
      {tidying && <TidyNames clientId={clientId} parties={list.data} onClose={() => setTidying(false)} />}
      <Reveal open={adding}>
        <Card className="mb-3 grid gap-3 p-5">
          <h2 className="text-[15px] font-semibold text-heading">New party</h2>
          <PartyEditor clientId={clientId} party={null} onClose={() => setAdding(false)} />
        </Card>
      </Reveal>
      <PartiesFound clientId={clientId} />
      {list.data.length === 0 ? (
        <EmptyState title="No parties yet">Parties are the people and businesses the client pays or is paid by. They are added as you confirm payees in Review.</EmptyState>
      ) : shown.length === 0 ? (
        <EmptyState title="No party matches">Clear the search box or the filter to see them all.</EmptyState>
      ) : (
        <GridTable
          id="parties"
          section="partyList"
          caption="Parties"
          exportName="Parties"
          columns={columns}
          rows={shown}
          resetKey={`${role}|${q}`}
          rowKey={(p) => p.id}
          selectedKey={open}
          onOpen={manage ? (p) => toggle(p.id) : undefined}
          actions={
            manage
              ? (p) => (
                  <Button size="sm" variant="outline" aria-expanded={open === p.id} aria-label={`${open === p.id ? 'Close' : 'Edit'} ${p.canonical_name}`} onClick={() => toggle(p.id)}>
                    {open === p.id ? 'Close' : 'Edit'}
                  </Button>
                )
              : undefined
          }
          detail={(p) => {
            const isOpen = open === p.id
            if (!isOpen && closing !== p.id) return undefined
            const mine = rulesOf(p.id)
            return (
              <Collapse open={isOpen}>
                            <div className="grid gap-6 px-5 py-6 sm:pl-[3.75rem] sm:pr-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:gap-12 [&>*]:min-w-0">
                              <PartyEditor clientId={clientId} party={p} onClose={() => setOpen(null)} />
                              <div className="grid content-start gap-2">
                                <h3 className="text-sm text-muted-foreground">Rules for this payee</h3>
                                {mine.length === 0 ? (
                                  <p className="text-sm text-muted-foreground">No rule yet. Place a row from this payee in Review with “Remember this” ticked to make one.</p>
                                ) : (
                                  <ul className="divide-y divide-border-strong rounded-lg border border-border-strong bg-card text-sm">
                                    {mine.map((r) => (
                                      <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                                        <RuleSentence rule={r} />
                                        <span className="num text-xs text-muted-foreground">used {r.hit_count}</span>
                                      </li>
                                    ))}
                                  </ul>
                                )}
                              </div>
                            </div>
                          </Collapse>
            )
          }}
        />
      )}
    </div>
  )
}

/** The party's fields with Save and Cancel, in place of a dialog: opened under its row, or as a new party above the list. */
function PartyEditor({ clientId, party, onClose }: { clientId: string; party: Party | null; onClose: () => void }) {
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  const [name, setName] = useState(party?.canonical_name ?? '')
  const [gstin, setGstin] = useState(party?.gstin ?? '')
  const [role, setRole] = useState<string>(party?.role ?? 'VENDOR')
  const [tds, setTds] = useState<string>(party?.tds_section ?? '')
  const [rcm, setRcm] = useState(party?.rcm_default ?? false)
  const [msme, setMsme] = useState(party?.msme ?? false)
  const [udyam, setUdyam] = useState(party?.udyam_no ?? '')
  const [active, setActive] = useState(party?.is_active ?? true)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)

  async function save() {
    const body = { canonical_name: name.trim(), role, gstin: gstin.trim().toUpperCase(), tds_section: tds, rcm_default: rcm, msme, udyam_no: udyam.trim().toUpperCase(), is_active: active, expected_version: party?.version }
    setSaving(true)
    setErrors({})
    try {
      const saved = party
        ? await raw.patch<Party>(`${V1}/clients/${clientId}/parties/${party.id}/`, body)
        : await raw.post<Party>(`${V1}/clients/${clientId}/parties/`, body)
      if (saved?.id) upsertInCache(queryClient, partiesQuery(clientId).queryKey, saved)
      void invalidate()
      toast.success('Party saved')
      onClose()
    } catch (e) {
      if (isApiError(e) && e.code === 'stale_edit') void queryClient.invalidateQueries({ queryKey: partiesQuery(clientId).queryKey })
      if (isApiError(e) && Object.keys(e.fields).length) setErrors(Object.fromEntries(Object.entries(e.fields).map(([k, v]) => [k, v[0] ?? ''])))
      else setErrors({ root: messageOf(e) })
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="grid content-start gap-3"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        if (name.trim().length >= 2) void save()
      }}
    >
      <div className="grid items-start gap-3 sm:grid-cols-2">
        <Field label="Name" error={errors.canonical_name}>
          {(p) => <Input {...p} autoFocus={!party} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="GSTIN (optional)" hint="15 characters, for example 27ABCDE1234F1Z5." error={errors.gstin}>
          {(p) => <Input {...p} className="font-mono uppercase" maxLength={15} value={gstin} onChange={(e) => setGstin(e.target.value)} />}
        </Field>
      </div>
      {party?.gstin && gstin.trim().toUpperCase() === party.gstin && (
        <GstinCheckPanel clientId={clientId} partyId={party.id} bookName={name} onUseName={setName} />
      )}
      <div className="grid items-start gap-3 sm:grid-cols-2">
        <Field label="Role" error={errors.role}>
          {(p) => (
            <Select {...p} value={role} onChange={(e) => setRole(e.target.value)}>
              {PARTY_ROLES.map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="TDS normally deducted">
          {(p) => (
            <Select {...p} value={tds} onChange={(e) => setTds(e.target.value)}>
              {TDS_SECTIONS.map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        <Checkbox label="Reverse charge by default" checked={rcm} onChange={(e) => setRcm(e.target.checked)} />
        <Checkbox label="Micro or small enterprise (MSMED Act)" checked={msme} onChange={(e) => setMsme(e.target.checked)} />
      </div>
      <div className="grid items-start gap-3 sm:grid-cols-2">
        <Field label="Udyam number (optional)" hint="Like UDYAM-MH-12-0001234. Splits their dues out of Trade payables." error={errors.udyam_no}>
          {(p) => <Input {...p} className="font-mono uppercase" maxLength={19} value={udyam} onChange={(e) => setUdyam(e.target.value)} />}
        </Field>
      </div>
      {party && <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} />}
      {errors.root && (
        <p role="alert" className="text-sm text-destructive">
          {errors.root}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" loading={saving} disabled={name.trim().length < 2}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
        <Button type="button" variant="ghost" onClick={onClose} disabled={saving}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

// --- Rules --------------------------------------------------------------------------------------

const MATCH_LABEL: Record<string, string> = {
  PARTY_EQUALS: 'Payee is',
  PARTY_CONTAINS: 'Payee contains',
  NARRATION_CONTAINS: 'Narration contains',
  CHANNEL_IS: 'Mode is',
  REGEX: 'Pattern (advanced)',
}
const SOURCE_LABEL: Record<string, string> = { SEED: 'Built in', LEARNED: 'Learned', MANUAL: 'Written by hand' }
const DIRECTION_LABEL: Record<string, string> = { ANY: 'Paid or received', DEBIT: 'Money out', CREDIT: 'Money in' }

function Rules({ clientId }: { clientId: string }) {
  const { can } = useSession()
  const list = useQuery(rulesQuery(clientId))
  const ledgers = useQuery(ledgersQuery(clientId))
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  const [creating, setCreating] = useState(false)
  const [checking, setChecking] = useState<Rule | null>(null)
  const [chosen, setChosen] = useState<Record<string, boolean>>({})
  const queue = useRef<Record<string, Promise<void>>>({})
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  const [removing, setRemoving] = useState<Set<string>>(new Set())
  const manage = can('suggestion.edit')

  if (list.isPending) return <Spinner />
  if (list.error) return <ErrorState error={list.error} retry={() => void list.refetch()} />

  // The switch is drawn from what you last chose, not from the server, so it moves on the click itself and shows a small spinner
  // until the server has it. Quick clicks are collapsed: after a short pause only the final choice is sent (nothing at all if
  // it is back where the server already had it), one request at a time per rule so they cannot arrive out of order. The
  // server's answer is read back afterwards; if it refuses, the switch returns to what the server holds.
  const isOn = (r: Rule) => chosen[r.id] ?? !!r.is_active
  function toggle(r: Rule) {
    const next = !isOn(r)
    setChosen((c) => ({ ...c, [r.id]: next }))
    const settle = () => setChosen((c) => (c[r.id] === next ? Object.fromEntries(Object.entries(c).filter(([k]) => k !== r.id)) : c))
    clearTimeout(timers.current[r.id])
    timers.current[r.id] = setTimeout(() => {
      queue.current[r.id] = (queue.current[r.id] ?? Promise.resolve()).then(async () => {
        if (next === !!r.is_active) return settle()
        try {
          await raw.patch(`${V1}/clients/${clientId}/rules/${r.id}/`, { is_active: next })
          await queryClient.invalidateQueries({ queryKey: rulesQuery(clientId).queryKey })
          void invalidate()
        } catch (e) {
          toast.error(messageOf(e))
        } finally {
          settle()
        }
      })
    }, 300)
  }
  // Deleting waits for the server: the row dims and its button spins, then the row leaves.
  async function remove(r: Rule) {
    setRemoving((ids) => new Set(ids).add(r.id))
    try {
      await raw.delete(`${V1}/clients/${clientId}/rules/${r.id}/`)
      queryClient.setQueryData<Rule[]>(rulesQuery(clientId).queryKey, (rows) => rows?.filter((x) => x.id !== r.id))
      void invalidate()
      toast.success('Rule deleted')
    } catch (e) {
      toast.error(messageOf(e))
    } finally {
      setRemoving((ids) => {
        const next = new Set(ids)
        next.delete(r.id)
        return next
      })
    }
  }

  const wordsOf = (r: Rule) => `${MATCH_LABEL[r.match_type ?? ''] ?? r.match_type} ${r.pattern}, ${DIRECTION_LABEL[r.direction ?? 'ANY']}, to ${r.ledger_name}`
  const columns: GridColumn<Rule>[] = [
    {
      key: 'when',
      header: 'When',
      optional: false,
      value: (r) => r.pattern,
      text: (r) => `${MATCH_LABEL[r.match_type ?? ''] ?? r.match_type} ${r.pattern}`,
      cell: (r) => (
        <>
          {MATCH_LABEL[r.match_type ?? ''] ?? r.match_type} <strong className="font-semibold text-heading">{r.pattern}</strong>
        </>
      ),
    },
    { key: 'money', header: 'Money', priority: 2, className: 'whitespace-nowrap', value: (r) => DIRECTION_WORDS[r.direction ?? 'ANY'] },
    { key: 'ledger', header: 'Place in', optional: false, value: (r) => r.ledger_name, cell: (r) => <span className="font-medium text-heading">{r.ledger_name}</span> },
    { key: 'source', header: 'Where it came from', priority: 3, className: 'whitespace-nowrap', value: (r) => SOURCE_LABEL[r.source] ?? r.source },
    { key: 'sure', header: 'Sure', align: 'right', priority: 3, value: (r) => Math.round((r.confidence ?? 0) * 100), text: (r) => `${Math.round((r.confidence ?? 0) * 100)}%` },
    { key: 'used', header: 'Used', align: 'right', priority: 2, value: (r) => r.hit_count },
    { key: 'last', header: 'Last used', priority: 3, className: 'whitespace-nowrap', value: (r) => r.last_hit_at, text: (r) => (r.last_hit_at ? formatDate(r.last_hit_at.slice(0, 10)) : '') },
  ]
  const sorted = [...list.data].sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0) || b.hit_count - a.hit_count)
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-2xl text-sm text-muted-foreground">
          Rules place new rows automatically. Most are learned when you place a row in Review with “Remember this” ticked. A rule written by
          hand outranks a learned one.
        </p>
        {manage && (
          <Button onClick={() => setCreating(true)}>
            <Plus /> New rule
          </Button>
        )}
      </div>
      {sorted.length === 0 ? (
        <EmptyState title="No rules yet">Rules appear here as you place rows in Review with “Remember this” ticked.</EmptyState>
      ) : (
        <GridTable
          id="rules"
          section="rules"
          caption="Rules"
          exportName="Rules"
          columns={columns}
          rows={sorted}
          rowKey={(r) => r.id}
          rowClassName={(r) => cn('transition-opacity', removing.has(r.id) && 'pointer-events-none opacity-60', !isOn(r) && 'text-muted-foreground')}
          actions={(r) => {
            const words = wordsOf(r)
            return (
              <span className="inline-flex items-center gap-1">
                {r.source !== 'SEED' && (
                  <Button size="sm" variant="ghost" onClick={() => setChecking(r)} aria-label={`Check rule: ${words}`}>
                    Check
                  </Button>
                )}
                {manage && r.source !== 'SEED' && (
                  <Button size="sm" variant="ghost" onClick={() => void remove(r)} loading={removing.has(r.id)} aria-label={`Delete rule: ${words}`}>
                    <Trash2 />
                  </Button>
                )}
                <Switch checked={isOn(r)} pending={r.id in chosen} disabled={!manage} label={`Active: ${words}`} onChange={() => toggle(r)} />
              </span>
            )
          }}
        />
      )}
      {checking && (
        <RuleCheck
          clientId={clientId}
          rule={checking}
          manage={manage}
          ledgers={(ledgers.data ?? []).filter((l) => l.status === 'ACTIVE' && l.is_active)}
          onClose={() => setChecking(null)}
        />
      )}
      {creating && <RuleForm clientId={clientId} ledgers={(ledgers.data ?? []).filter((l) => l.status === 'ACTIVE' && l.is_active)} onClose={() => setCreating(false)} />}
    </div>
  )
}

/** What a payee rule rests on: the rows it came from and where each went, with a way to send the payee somewhere else. */
function RuleCheck({ clientId, rule, ledgers, manage, onClose }: { clientId: string; rule: Rule; ledgers: LedgerAccount[]; manage: boolean; onClose: () => void }) {
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  const evidence = useQuery({
    queryKey: ['rule-evidence', clientId, rule.id],
    queryFn: () => raw.get<RuleEvidence>(`${V1}/clients/${clientId}/rules/${rule.id}/evidence/`),
  })
  const [ledger, setLedger] = useState(rule.ledger)
  const [saving, setSaving] = useState(false)
  const found = evidence.data

  async function save() {
    setSaving(true)
    try {
      const saved = await raw.patch<Rule>(`${V1}/clients/${clientId}/rules/${rule.id}/`, { ledger })
      if (saved?.id) upsertInCache(queryClient, rulesQuery(clientId).queryKey, saved)
      void invalidate()
      toast.success('Rule changed; it applies to rows uploaded from now on')
      onClose()
    } catch (e) {
      toast.error(messageOf(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !saving && onClose()}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>Check this rule</DialogTitle>
          <DialogDescription>
            <RuleSentence rule={rule} />
          </DialogDescription>
        </DialogHeader>
        {evidence.isPending ? (
          <Spinner />
        ) : evidence.error ? (
          <ErrorState error={evidence.error} retry={() => void evidence.refetch()} />
        ) : !found?.supported ? (
          <p className="text-sm text-muted-foreground">This rule matches on the narration, not on a payee, so there are no past rows to count for it.</p>
        ) : (
          <div className="grid gap-3 text-sm">
            <p>
              {found.total ? (
                <>
                  <strong className="font-semibold text-heading">{found.payee}</strong>: <span className="num">{found.to_this_ledger}</span> of{' '}
                  <span className="num">{found.total}</span> placed rows went to <strong className="font-semibold text-heading">{rule.ledger_name}</strong>.
                </>
              ) : (
                'No placed rows from this payee were found; the rule may have come from a Tally import or from rows since removed.'
              )}
            </p>
            {!!found.elsewhere?.length && (
              <p className="text-muted-foreground">
                The others went to: {found.elsewhere.map((e) => `${e.ledger} (${e.count})`).join(', ')}.
              </p>
            )}
            {!!found.examples?.length && (
              <ul className="divide-y divide-border-strong rounded-lg border border-border-strong">
                {found.examples.map((x, i) => (
                  <li key={i} className="flex flex-wrap items-baseline justify-between gap-x-4 px-3 py-2">
                    <span className="min-w-0 flex-1 basis-60 break-words">
                      {formatDate(x.date)} · {x.narration}
                    </span>
                    <span className="num whitespace-nowrap">
                      <Money paise={x.paise} /> {x.is_debit ? 'out' : 'in'} → {x.ledger}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {manage && (
          <Field label="Place this payee in">
            {(p) => (
              <Select {...p} value={ledger} onChange={(e) => setLedger(e.target.value)}>
                {ledgers.map((l) => (
                  <option key={l.id} value={l.id}>{l.name}</option>
                ))}
              </Select>
            )}
          </Field>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={saving}>Close</Button>
          {manage && (
            <Button onClick={() => void save()} loading={saving} disabled={ledger === rule.ledger}>
              Save change
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function RuleForm({ clientId, ledgers, onClose }: { clientId: string; ledgers: LedgerAccount[]; onClose: () => void }) {
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  const [matchType, setMatchType] = useState('NARRATION_CONTAINS')
  const [pattern, setPattern] = useState('')
  const [direction, setDirection] = useState('ANY')
  const [ledger, setLedger] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  async function save() {
    setSaving(true)
    try {
      const saved = await raw.post<Rule>(`${V1}/clients/${clientId}/rules/`, { match_type: matchType, pattern: pattern.trim(), direction, ledger })
      if (saved?.id) upsertInCache(queryClient, rulesQuery(clientId).queryKey, saved)
      void invalidate()
      toast.success('Rule created; it applies to rows uploaded from now on')
      onClose()
    } catch (e) {
      setError(isApiError(e) ? (e.field('pattern') ?? e.message) : messageOf(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !saving && onClose()}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>New rule</DialogTitle>
          <DialogDescription>Rows that match are placed in the ledger automatically, for you to check before posting.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="When">
            {(p) => (
              <Select {...p} value={matchType} onChange={(e) => setMatchType(e.target.value)}>
                {Object.entries(MATCH_LABEL).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Text" error={error ?? undefined}>
            {(p) => <Input {...p} autoFocus value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="e.g. ELECTRICITY" />}
          </Field>
        </div>
        <Field label="Direction">
          {(p) => (
            <Select {...p} value={direction} onChange={(e) => setDirection(e.target.value)}>
              {Object.entries(DIRECTION_LABEL).map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Place in ledger">
          {(p) => (
            <Select {...p} value={ledger} onChange={(e) => setLedger(e.target.value)}>
              <option value="">Choose a ledger…</option>
              {ledgers.map((l) => (
                <option key={l.id} value={l.id}>{l.name}</option>
              ))}
            </Select>
          )}
        </Field>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={saving}>Cancel</Button>
          <Button onClick={() => void save()} loading={saving} disabled={!pattern.trim() || !ledger}>Create rule</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
