import { Badge } from '@/components/ui/badge'
import type { Details, TicketState, TicketTopic } from '@/api/queries/support'

export const TOPICS: Record<TicketTopic, string> = { problem: 'Something is not working', question: 'A question', billing: 'Our bill or plan', request: 'A suggestion' }
export const OFTEN = ['Every time', 'Sometimes', 'It happened once', 'I have not tried again']

export function StateBadge({ state }: { state: TicketState }) {
  if (state === 'resolved') return <Badge tone="done">Resolved</Badge>
  if (state === 'waiting') return <Badge tone="attention">Waiting for you</Badge>
  return <Badge tone="info">With support</Badge>
}

const TOLD: [string, string][] = [['steps', 'What you were doing'], ['expected', 'What should have happened'], ['often', 'How often'], ['where', 'Client, file or entry']]

const answered = (status: number) => (status >= 500 ? 'the server failed' : status === 404 ? 'not found' : status === 403 ? 'not allowed' : 'refused')

/** Everything that goes with a ticket besides the words and files, said plainly. */
export function sentAlong(d: Details): [string, string][] {
  const listed = (key: string) => (Array.isArray(d[key]) ? (d[key] as unknown[]) : [])
  const failures = listed('failures') as { method: string; path: string; status: number | string; code: string }[]
  const found = (d.found ?? {}) as { role?: string; jobs?: { code: string; place?: string }[] }
  return [
    ...TOLD.map(([key, label]) => [label, String(d[key] ?? '')] as [string, string]),
    ['Page you were on', String(d.page ?? '')],
    ['Pages before that', listed('trail').join('\n')],
    ['Requests that failed', failures.map((f) => `${f.path}: ${answered(Number(f.status))} (${f.status})`).join('\n')],
    ['Errors on the page', listed('crashes').join('\n')],
    ['Uploads that failed today', (found.jobs ?? []).map((j) => [j.code.replaceAll('_', ' '), j.place].filter(Boolean).join(', ')).join('\n')],
    ['Your role', found.role ?? ''],
    ['Browser', String(d.browser ?? '')],
    ['Screen', String(d.screen ?? '')],
    ['Window', String(d.window ?? '')],
    ['Language and time zone', [d.language, d.timezone].filter(Boolean).join(', ')],
    ['App version', String(d.build ?? '')],
  ].filter((row): row is [string, string] => !!row[1])
}

export function SentAlong({ title, details, children }: { title: string; details: Details; children?: string }) {
  return (
    <details className="rounded-lg border bg-card px-4 py-2.5 text-sm">
      <summary className="cursor-pointer font-medium">{title}</summary>
      {children && <p className="mt-2 text-xs text-muted-foreground">{children}</p>}
      <dl className="mt-2 grid gap-x-4 gap-y-1.5 sm:grid-cols-[11rem_minmax(0,1fr)]">
        {sentAlong(details).map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="whitespace-pre-wrap [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}
