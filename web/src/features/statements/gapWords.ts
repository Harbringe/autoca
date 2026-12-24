import type { MissingPeriod } from '@/api/types'
import { formatDate } from '@/lib/format'

const shift = (iso: string, days: number) => {
  const day = new Date(`${iso}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + days)
  return day.toISOString().slice(0, 10)
}

/** The days a gap covers, in words: the day after the last one on file, to the day before the next. */
export function missingDays(gap: Pick<MissingPeriod, 'after' | 'before'>): string {
  const first = shift(gap.after, 1)
  const last = shift(gap.before, -1)
  // The statements run on without a day between them, but the balances do not meet: something on those two days is not on file.
  if (first > last) return `${formatDate(gap.after)} to ${formatDate(gap.before)}`
  return first === last ? formatDate(first) : `${formatDate(first)} to ${formatDate(last)}`
}
