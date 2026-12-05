import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { raw } from '@/api/client'
import { ResetScreen } from './ResetScreen'

vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, raw: { ...actual.raw, post: vi.fn() } }
})

function show() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResetScreen token="abc.def" />
    </QueryClientProvider>,
  )
}

describe('ResetScreen', () => {
  beforeEach(() => vi.mocked(raw.post).mockReset().mockResolvedValue({} as never))

  it('sends the token in the body with the new password, and says it is done', async () => {
    show()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'a long new passphrase' } })
    fireEvent.change(screen.getByLabelText('Type it again'), { target: { value: 'a long new passphrase' } })
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }))
    await waitFor(() => expect(raw.post).toHaveBeenCalledWith('/auth/reset/', { token: 'abc.def', password: 'a long new passphrase' }))
    expect(await screen.findByText(/password has been changed/i)).toBeInTheDocument()
  })

  it('does not send two passwords that differ', () => {
    show()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'one passphrase here' } })
    fireEvent.change(screen.getByLabelText('Type it again'), { target: { value: 'another passphrase' } })
    expect(screen.getByRole('button', { name: 'Change password' })).toBeDisabled()
    expect(raw.post).not.toHaveBeenCalled()
  })
})
