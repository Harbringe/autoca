import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { BooksProgressCard } from './BooksProgress'

const card = (imported?: { count: number; date_from: string; date_to: string }) =>
  render(
    <BooksProgressCard fy={2025} months={[]} progress={{ due: 12, done: 0, missing: [], partial: [] }} hasStatements={false} imported={imported} nextTitle={null} nextAction={null} signedOffThrough={null} upload={null} />,
  )

describe('Books with no bank statement', () => {
  it('shows what Tally brought in instead of looking empty', () => {
    card({ count: 3710, date_from: '2025-04-01', date_to: '2026-03-31' })
    expect(screen.getByTestId('tally-in-books')).toHaveTextContent('3710 vouchers from Tally are in the books, dated 01-04-2025 to 31-03-2026.')
    expect(screen.getByText(/Upload the bank statements that start after 31-03-2026/)).toBeInTheDocument()
  })

  it('asks for the first statement when there is nothing at all', () => {
    card()
    expect(screen.queryByTestId('tally-in-books')).toBeNull()
    expect(screen.getByText(/No statements have been uploaded yet/)).toBeInTheDocument()
  })
})
