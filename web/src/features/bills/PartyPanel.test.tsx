import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { InvoiceReading } from '@/api/types'
import { FailedChecks } from '@/features/purchases/FailedChecks'
import { PartyPanel } from './PartyPanel'

const READ = { name: 'VIMAL KIRANA', gstin: '', original: 'विमल किराणा', address: 'Market Road' }

describe('PartyPanel', () => {
  it('shows what the bill says and who it was taken for, and warns only when that is a guess', () => {
    const { rerender } = render(<PartyPanel label="Customer" read={READ} party={{ name: 'Vimal Kirana Stores', gstin: '' }} how="sound" isNew={false} />)
    expect(screen.getByText('विमल किराणा')).toBeInTheDocument()
    expect(screen.getByText('Market Road')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Vimal Kirana Stores is already on file: the name sounds the same.')
    rerender(<PartyPanel label="Customer" read={READ} party={{ name: 'Vimal Kirana Stores', gstin: '' }} how="alike" isNew={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('Change it if this is someone else.')
    rerender(<PartyPanel label="Customer" read={READ} isNew />)
    expect(screen.getByRole('status')).toHaveTextContent('New customer')
  })
})

describe('FailedChecks', () => {
  it('goes to the box where the failed check is put right', () => {
    const reading = { checks: [{ name: 'invoice_no', ok: false, detail: 'The invoice number could not be found.' }, { name: 'gstin', ok: true, detail: '' }] } as unknown as InvoiceReading
    render(<><FailedChecks reading={reading} formId="f" /><form id="f"><div data-bill-part="number"><input aria-label="Bill no." /></div></form></>)
    screen.getByRole('button', { name: /invoice number/ }).click()
    expect(screen.getByLabelText('Bill no.')).toHaveFocus()
  })
})
