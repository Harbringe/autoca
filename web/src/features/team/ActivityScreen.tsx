// Activity log: every change anyone made in the firm, in words, newest first. Read-only.
// The server turns each request into a sentence and names the client it touched.

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { auditLog } from '@/api/queries/audit'
import { usePageSize } from '@/lib/pageSizes'
import type { AuditRow } from '@/api/types'
import { EmptyState, ErrorState, PageHeader } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/controls'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { formatDateTime } from '@/lib/format'
import { usePageTitle } from '@/lib/title'
import { useSession } from '@/session/session'

const columns: GridColumn<AuditRow>[] = [
  { key: 'at', header: 'When', value: (r) => r.at, text: (r) => formatDateTime(r.at), cell: (r) => <span className="num whitespace-nowrap text-muted-foreground">{formatDateTime(r.at)}</span> },
  { key: 'who', header: 'Who', value: (r) => r.who, cell: (r) => <span title={r.email ?? undefined}>{r.who}</span> },
  {
    key: 'action',
    header: 'What happened',
    optional: false,
    value: (r) => r.action,
    cell: (r) =>
      r.client_id ? (
        <Link to="/clients/$clientId" params={{ clientId: r.client_id }} className="hover:underline">
          {r.action}
        </Link>
      ) : (
        r.action
      ),
  },
  {
    key: 'outcome',
    header: 'Outcome',
    value: (r) => (r.succeeded ? 'Done' : `Refused (${r.status_code})`),
    priority: 2,
    cell: (r) => (r.succeeded ? <Badge tone="done">Done</Badge> : <Badge tone="danger">Refused ({r.status_code})</Badge>),
  },
]

export function ActivityScreen() {
  usePageTitle('Activity log')
  const { can } = useSession()
  const size = usePageSize('activity')
  const [page, setPage] = useState(1)
  const [failed, setFailed] = useState(false)
  const log = useQuery({ ...auditLog(page, failed, size), enabled: can('audit.view') })
  if (!can('audit.view')) return <EmptyState title="Not available">The activity log is for firm administrators.</EmptyState>
  if (log.error) return <ErrorState error={log.error} retry={() => void log.refetch()} />
  const pages = Math.max(1, Math.ceil((log.data?.count ?? 0) / size))
  return (
    <div className="grid gap-3">
      <PageHeader title="Activity log" description="Who changed what, and when. It cannot be edited or deleted." className="mb-0" />
      <Checkbox
        label="Only requests that were refused"
        checked={failed}
        onChange={(e) => {
          setFailed(e.target.checked)
          setPage(1)
        }}
      />
      <GridTable
        id="activity"
        section="activity"
        exportName="Activity log"
        server={{ page: Math.min(page, pages), pages, total: log.data?.count ?? 0, size, setPage }}
        caption="Activity log"
        columns={columns}
        rows={log.data?.results}
        loading={log.isLoading}
        rowKey={(r) => r.id}
        instead={<EmptyState title="Nothing recorded">{failed ? 'No refused requests.' : 'Changes made in the firm appear here.'}</EmptyState>}
      />
    </div>
  )
}
