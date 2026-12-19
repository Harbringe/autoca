// The audit trail: every change to the client's vouchers and to its ledgers, parties and rules, newest first, with who made it and
// what it was before and after. Filter by kind, date or text; open a change to see only the fields that moved.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { auditTrail, type AuditRow, type ChangeKind } from '@/api/queries/auditTrail'
import { GridTable } from '@/components/ca/GridTable'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { formatDateTime } from '@/lib/format'
import { usePageSize } from '@/lib/pageSizes'

const KIND_LABEL: Record<string, string> = { ENTRY: 'Voucher', LEDGER: 'Ledger', PARTY: 'Party', RULE: 'Rule', SETTING: 'Setting', ITEM: 'Stock item', GODOWN: 'Godown' }

const show = (value: unknown) => (value === undefined || value === null || value === '' ? '(none)' : typeof value === 'object' ? JSON.stringify(value) : String(value))

/** The fields whose value differs, each with what it was and what it became. */
function changedFields(row: AuditRow): { field: string; before: unknown; after: unknown }[] {
  const names = [...new Set([...Object.keys(row.before ?? {}), ...Object.keys(row.after ?? {})])]
  return names.filter((n) => JSON.stringify(row.before?.[n]) !== JSON.stringify(row.after?.[n])).map((field) => ({ field, before: row.before?.[field], after: row.after?.[field] }))
}

export function AuditTrailScreen({ clientId }: { clientId: string }) {
  const [kind, setKind] = useState<'' | ChangeKind>('')
  const [q, setQ] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const size = usePageSize('activity')
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<string | null>(null)
  const list = useQuery(auditTrail(clientId, { kind, q, from, to, offset: (page - 1) * size, limit: size }))

  // Any change to a filter starts again from the first page.
  function change<T>(set: (v: T) => void, value: T) {
    set(value)
    setPage(1)
  }

  return (
    <div className="grid gap-3">
      <Card className="flex flex-wrap items-end gap-3 p-3">
        <Select aria-label="Kind of change" className="w-44" value={kind} onChange={(e) => change(setKind, e.target.value as '' | ChangeKind)}>
          <option value="">Everything</option>
          <option value="ENTRY">Vouchers</option>
          <option value="LEDGER">Ledgers</option>
          <option value="PARTY">Parties</option>
          <option value="RULE">Rules</option>
          <option value="SETTING">Settings</option>
          <option value="ITEM">Stock items</option>
          <option value="GODOWN">Godowns</option>
          <option value="CENTRE">Cost centres</option>
          <option value="BUDGET">Budgets</option>
          <option value="CHEQUE">Cheques</option>
        </Select>
        <Input aria-label="Search the changes" placeholder="Search…" className="w-56" value={q} onChange={(e) => change(setQ, e.target.value)} />
        <Input aria-label="From" type="date" className="w-40" value={from} onChange={(e) => change(setFrom, e.target.value)} />
        <Input aria-label="To" type="date" className="w-40" value={to} onChange={(e) => change(setTo, e.target.value)} />
      </Card>

      {list.isPending ? (
        <Spinner />
      ) : list.error ? (
        <ErrorState error={list.error} retry={() => void list.refetch()} />
      ) : list.data.results.length === 0 ? (
        <EmptyState title="Nothing has been changed">Vouchers made or changed, and changes to ledgers, parties, rules and settings are listed here as they happen.</EmptyState>
      ) : (
        <GridTable
          id="audit-trail"
          section="activity"
          caption="Changes"
          exportName="Audit trail"
          rows={list.data.results}
          rowKey={(r) => r.id}
          server={{ page, pages: Math.max(1, Math.ceil(list.data.count / size)), total: list.data.count, size, setPage }}
          columns={[
            { key: 'at', header: 'When', className: 'whitespace-nowrap', value: (r) => r.at, text: (r) => formatDateTime(r.at) },
            { key: 'who', header: 'Who', priority: 2, value: (r) => r.actor_name || 'The assistant' },
            { key: 'kind', header: 'Kind', priority: 2, value: (r) => KIND_LABEL[r.kind] ?? r.kind },
            { key: 'action', header: 'Change', value: (r) => r.action_display, cell: (r) => <span className="font-medium">{r.action_display}</span> },
            { key: 'label', header: 'What', optional: false, value: (r) => r.label },
            { key: 'note', header: 'Note', priority: 3, value: (r) => r.note, cell: (r) => <span className="text-muted-foreground">{r.note}</span> },
          ]}
          actions={(r) =>
            changedFields(r).length > 0 ? (
              <Button size="sm" variant="ghost" aria-expanded={open === r.id} aria-label={`Show what changed: ${r.label}`} onClick={() => setOpen(open === r.id ? null : r.id)}>
                {open === r.id ? 'Hide' : 'What changed'}
              </Button>
            ) : null
          }
          detail={(r) =>
            open === r.id ? (
              <dl data-testid={`diff-${r.id}`} className="grid gap-1 px-4 py-3">
                {changedFields(r).map((f) => (
                  <div key={f.field} className="flex flex-wrap gap-x-2">
                    <dt className="font-medium">{f.field}</dt>
                    <dd className="text-muted-foreground">
                      {show(f.before)} → {show(f.after)}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : undefined
          }
        />
      )}
    </div>
  )
}
