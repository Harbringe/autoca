import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { MissingPeriod } from '@/api/types'
import { missingDays } from './gapWords'
import { MissingPeriods } from './MissingPeriods'

const gap = (after: string, before: string) => ({ after, before, from_display: '₹10.00', to_display: '₹7.00', movement_display: '-₹3.00' }) as MissingPeriod

it('names the days that no statement covers', () => {
  expect(missingDays(gap('2026-08-31', '2026-09-27'))).toBe('01-09-2026 to 26-09-2026')
  expect(missingDays(gap('2026-08-30', '2026-09-01'))).toBe('31-08-2026')
  // Nothing between the two statements, but their balances do not meet.
  expect(missingDays(gap('2026-08-31', '2026-09-01'))).toBe('31-08-2026 to 01-09-2026')
})

it('says how much is not accounted for, and says nothing when nothing is missing', () => {
  const { container, rerender } = render(<MissingPeriods gaps={[gap('2026-08-31', '2026-09-27')]} />)
  expect(screen.getByRole('status')).toHaveTextContent('Missing: 01-09-2026 to 26-09-2026. The balance goes from ₹10.00 to ₹7.00, so -₹3.00 is not accounted for.')
  rerender(<MissingPeriods gaps={[]} />)
  expect(container).toBeEmptyDOMElement()
})
