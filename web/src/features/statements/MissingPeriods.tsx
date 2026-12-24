import { CircleAlert } from 'lucide-react'
import type { MissingPeriod } from '@/api/types'
import { missingDays } from './gapWords'

/** Periods with no statement on file, and what the missing transactions must come to. Upload one that covers them and this goes away. */
export function MissingPeriods({ gaps, children }: { gaps: readonly MissingPeriod[]; children?: React.ReactNode }) {
  if (gaps.length === 0) return null
  return (
    <div role="status" className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-warning/40 bg-warning-bg px-4 py-3 text-sm">
      <div className="flex min-w-0 gap-3">
        <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
        <div className="grid min-w-0 gap-1">
          {gaps.map((gap) => (
            <p key={`${gap.after}-${gap.before}`}>
              <b className="font-semibold">Missing: {missingDays(gap)}.</b> The balance goes from {gap.from_display} to {gap.to_display}, so{' '}
              {gap.movement_display} is not accounted for.
            </p>
          ))}
          <p className="text-muted-foreground">
            Upload any statement that covers these days; days already on file are not counted twice. Until then the rest can be posted, but
            the books cannot be closed past the missing days.
          </p>
        </div>
      </div>
      {children}
    </div>
  )
}
