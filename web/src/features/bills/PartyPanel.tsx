// Who the bill says the other party is, beside who it was taken for and why, so a wrong match is seen at a glance.

import { Check, TriangleAlert, UserPlus } from 'lucide-react'
import { normaliseName } from '@/lib/names'
import type { PartyFacts } from './VoucherForm'

export type MatchedHow = 'gstin' | 'exact' | 'sound' | 'reading' | 'alike'

const HOW: Record<MatchedHow, { why: string; sure: boolean }> = {
  gstin: { why: 'same GSTIN', sure: true },
  exact: { why: 'same name, or a spelling confirmed before', sure: true },
  sound: { why: 'the name sounds the same', sure: true },
  reading: { why: 'another way to read this handwriting', sure: false },
  alike: { why: 'by a similar name', sure: false },
}

export function PartyPanel({ label, read, party, how, isNew }: { label: string; read: PartyFacts; party?: { name: string; gstin: string }; how?: MatchedHow; isNew: boolean }) {
  const match = how && HOW[how]
  const rows: [string, string][] = [
    ['Name on the bill', normaliseName(read.name)],
    ['As written', read.original ?? ''],
    ['GSTIN', read.gstin || (party?.gstin ? `${party.gstin} (from your records)` : 'None on the bill')],
    ['Address', read.address ?? ''],
  ]
  return (
    <section aria-label={`${label} details`} className="grid gap-2 rounded-md border bg-muted/40 px-3 py-2.5 text-sm">
      <p role="status" className={party && match && !match.sure ? 'flex items-start gap-1.5 text-warning' : 'flex items-start gap-1.5 text-foreground'}>
        {party ? match && !match.sure ? <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden /> : <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden /> : <UserPlus className="mt-0.5 size-4 shrink-0" aria-hidden />}
        <span>
          {party ? (
            <>
              <span className="font-medium">{normaliseName(party.name)}</span> is already on file
              {match ? `: ${match.why}.` : '.'}
              {match && !match.sure && ' Change it if this is someone else.'}
            </>
          ) : isNew ? (
            `New ${label.toLowerCase()}. Saving the bill adds them.`
          ) : (
            `Choose the ${label.toLowerCase()} above.`
          )}
        </span>
      </p>
      <dl className="grid gap-x-6 gap-y-1 @xl:grid-cols-2">
        {rows.filter(([, value]) => value).map(([name, value]) => (
          <div key={name} className="flex min-w-0 gap-2">
            <dt className="w-32 shrink-0 text-muted-foreground">{name}</dt>
            <dd className="min-w-0 break-words">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
