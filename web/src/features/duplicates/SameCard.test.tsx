import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { SameCard } from './SameCard'

const post = vi.hoisted(() => vi.fn(async () => ({ merged: 1, entries: 2 })))
vi.mock('@/api/client', () => ({
  api: {},
  raw: {
    get: async () => ({ duplicates: [{ kind: 'party', keep: { id: 'a', name: 'Asha Stores' }, others: [{ id: 'b', name: 'ASHA STORE' }], sure: false, why: 'The names sound the same.' }] }),
    post,
  },
}))
vi.mock('@/session/session', () => ({ useSession: () => ({ can: () => true }) }))

it('asks which to keep, then merges the other into it', async () => {
  render(<QueryClientProvider client={new QueryClient()}><SameCard clientId="c" kind="party" /></QueryClientProvider>)
  fireEvent.click(await screen.findByRole('button', { name: 'Merge ASHA STORE and Asha Stores' }))
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'b' } })
  fireEvent.click(screen.getByRole('button', { name: 'Merge' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/clients/c/duplicates/merge/', { kind: 'party', keep: 'b', others: ['a'] }))
})
