import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { get, post } from './api'
import { forget } from './feedback'
import { Signals } from './Signals'
import { useLoad, useRun } from './ui'

let answer: (body: unknown, status?: number) => void
const fetched = vi.fn()

beforeEach(() => {
  forget()
  fetched.mockReset().mockImplementation((path: string) =>
    path === '/auth/csrf/' ? Promise.resolve(new Response('{"csrfToken":"t"}')) : new Promise((resolve) => { answer = (body, status = 200) => resolve(new Response(JSON.stringify(body), { status })) }))
  vi.stubGlobal('fetch', fetched)
})
afterEach(() => vi.unstubAllGlobals())
const sent = () => fetched.mock.calls.filter(([path]) => path !== '/auth/csrf/')
const reply = (body: unknown, status?: number) => act(async () => answer(body, status))

function Change() {
  const { problem, run } = useRun(() => {})
  return <><button onClick={() => void run(() => post('/admin-api/x'))}>Change</button><p>{problem}</p><Signals /></>
}

it('marks the pressed button until the server answers, sends a double press once, and says it is done', async () => {
  render(<Change />)
  const button = screen.getByRole('button', { name: 'Change' })
  fireEvent.click(button)
  fireEvent.click(button)
  await waitFor(() => expect(sent()).toHaveLength(1))
  expect(button).toHaveAttribute('aria-busy', 'true')
  expect(document.querySelector('.working')).toHaveClass('on')
  await reply({})
  expect(await screen.findByText('Done')).toBeInTheDocument()
  expect(button).not.toHaveAttribute('aria-busy')
  expect(document.querySelector('.working')).not.toHaveClass('on')
  fireEvent.click(button)
  await waitFor(() => expect(sent()).toHaveLength(2))
  await reply({})
})

it('frees the button and says so when a change is refused', async () => {
  render(<Change />)
  const button = screen.getByRole('button', { name: 'Change' })
  fireEvent.click(button)
  await waitFor(() => expect(sent()).toHaveLength(1))
  await reply({ detail: 'Give a reason.' }, 400)
  expect(await screen.findByText('That did not go through. Give a reason.')).toBeInTheDocument()
  expect(button).not.toHaveAttribute('aria-busy')
})

function Shown({ of }: { of: string }) {
  const { data } = useLoad(() => get<{ n: number }>(`/admin-api/${of}`), of)
  return <p>{data ? `${of} ${data.n}` : 'blank'}</p>
}

it('draws a screen from last time at once, then with the new answer, and never with another screen’s', async () => {
  const first = render(<Shown of="a" />)
  expect(screen.getByText('blank')).toBeInTheDocument()
  await reply({ n: 1 })
  first.unmount()
  const other = render(<Shown of="b" />)
  expect(screen.getByText('blank')).toBeInTheDocument()
  await reply({ n: 9 })
  other.unmount()
  render(<Shown of="a" />)
  expect(screen.getByText('a 1')).toBeInTheDocument()
  await reply({ n: 2 })
  expect(screen.getByText('a 2')).toBeInTheDocument()
})

it('forgets what was shown after a change, even an answer asked for before it', async () => {
  const early = render(<Shown of="a" />)
  const late = answer
  const change = post('/admin-api/x')
  await waitFor(() => expect(sent()).toHaveLength(2))
  await reply({})
  await change
  await act(async () => late({ n: 1 }))
  early.unmount()
  render(<Shown of="a" />)
  expect(screen.getByText('blank')).toBeInTheDocument()
  await reply({ n: 3 })
})

it('shows nothing for what the page asks by itself', async () => {
  render(<Signals />)
  fireEvent.click(document.body)
  void get('/admin-api/support/pulse')
  expect(document.querySelector('.working')).not.toHaveClass('on')
  await reply({})
})
