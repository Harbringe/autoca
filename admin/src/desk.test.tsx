import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { get, post } from './api'
import { App } from './App'
import { byNeed, span, type Ticket } from './desk'

vi.mock('./api', async (real) => ({ ...(await real<object>()), get: vi.fn(), post: vi.fn(), download: vi.fn() }))

const now = Date.now()
const ago = (h: number) => new Date(now - h * 3_600_000).toISOString()
const T: Ticket = { number: 1001, subject: 'Cannot upload', topic: 'problem', priority: 'normal', state: 'open', firm_id: 'f1', firm_name: 'Sample Firm', from_name: 'Example Person', from_email: 'person@example.test', assigned_to: null, assigned_name: null, created_at: ago(30), updated_at: ago(30), waiting_since: ago(30), first_reply_at: null, resolved_at: null, seen_at: null }
const PEOPLE = [{ id: 'me', name: 'Example Agent' }, { id: 'p2', name: 'Another Agent' }]
let role = 'support'
let more: object[] = []
const DETAILS = {
  steps: 'Pressed upload', often: 'Every time', page: '/clients/c1/bank', browser: 'Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
  failures: [{ at: '2026-12-22T10:00:00Z', method: 'POST', path: '/api/v1/x/', status: '422', code: 'balance_chain_broken', id: 'req-9' }],
  found: { role: 'Staff', account: 'open', refused: [{ at: '2026-12-22T10:00:01Z', method: 'POST', path: '/api/v1/x/', status: '422', id: 'req-9' }], jobs: [{ at: '2026-12-22T09:00:00Z', kind: 'statement.ingest', code: 'balance_chain_broken', id: 'job-4', place: 'page 14', file: 'pdf' }] },
}

function serve(path: string) {
  if (path === '/admin-api/me') return Promise.resolve({ email: 'a@example.test', id: 'me', role })
  if (path === '/admin-api/support/tickets') return Promise.resolve({ tickets: [T, { ...T, number: 1002, subject: 'Old one', assigned_to: 'me', assigned_name: 'Example Agent', waiting_since: ago(2) }], people: PEOPLE, resolved_30d: { me: 3 }, first_reply_seconds: 5400 })
  if (path === '/admin-api/support/tickets/1001') return Promise.resolve({ ticket: T, people: PEOPLE, details: DETAILS, entries: [{ id: 1, at: T.created_at, kind: 'reply', from_firm: true, who: 'Example Person', text: 'It stops', files: [{ id: 'p', name: 'shot.png', size: 2048, kind: 'image' }, { id: 'v', name: 'screen.webm', size: 3145728, kind: 'video' }] }, ...more] })
  if (path.startsWith('/admin-api/support/tickets/1001/live')) return Promise.resolve({ stamp: String(more.length), here: 'Example Person', typing: true })
  if (path.startsWith('/admin-api/support/pulse')) return Promise.resolve({ stamp: 1, waiting: 2 })
  if (path === '/admin-api/agents') return Promise.resolve({ agents: [] })
  return Promise.reject(new Error(`not asked for: ${path}`))
}

describe('the support desk', () => {
  beforeEach(() => {
    location.hash = ''
    role = 'support'
    more = []
    vi.mocked(get).mockReset().mockImplementation(serve as never)
    vi.mocked(post).mockReset().mockResolvedValue({} as never)
  })

  it('gives a support person Tickets and Incidents only, whatever address they type', async () => {
    location.hash = '#/costs'
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Tickets' })).toBeInTheDocument()
    expect(within(screen.getByRole('navigation')).getAllByRole('button').map((b) => b.textContent)).toEqual(['Tickets2', 'Incidents', 'Sign out'])
    expect(document.title).toBe('(2) AutoCA support')
    expect([...new Set(vi.mocked(get).mock.calls.map(([p]) => p))].sort()).toEqual(['/admin-api/me', '/admin-api/support/pulse', '/admin-api/support/tickets'])
  })

  it('sends a reply to the firm, and a private note marked as one', async () => {
    location.hash = '#/tickets/1001'
    render(<App />)
    const box = await screen.findByLabelText(/^Sample Firm will read this/)
    expect(screen.queryByRole('button', { name: 'Sample Firm' })).toBeNull() // no way from here to the firm's page
    fireEvent.change(box, { target: { value: 'Which bank?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send reply' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/support/tickets/1001/reply', { text: 'Which bank?', then: 'waiting' }))
    await waitFor(() => expect(box).toHaveValue(''))
    fireEvent.click(screen.getByRole('button', { name: 'Private note' }))
    fireEvent.change(screen.getByLabelText('Only the support desk sees this'), { target: { value: 'Half a thought' } })
    fireEvent.click(screen.getByRole('button', { name: 'Reply to the firm' }))
    expect(screen.getByLabelText(/^Sample Firm will read this/)).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'Private note' }))
    fireEvent.change(screen.getByLabelText('Only the support desk sees this'), { target: { value: 'Seen before' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save note' }))
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/admin-api/support/tickets/1001/reply', { text: 'Seen before', note: true }))
  })

  it('shows a new message without being asked, and says when the firm is writing', async () => {
    location.hash = '#/tickets/1001'
    render(<App />)
    expect(await screen.findByText('Example Person is writing…')).toBeInTheDocument()
    expect(screen.queryByText('It works now')).toBeNull()
    more = [{ id: 2, at: T.created_at, kind: 'reply', from_firm: true, who: 'Example Person', text: 'It works now', files: [] }]
    expect(await screen.findByText('It works now', {}, { timeout: 4000 })).toBeInTheDocument()
  })

  it('sends a picture with a private note as a private note, and never says a note is being written', async () => {
    URL.createObjectURL = () => 'blob:x'
    URL.revokeObjectURL = () => {}
    location.hash = '#/tickets/1001'
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Private note' }))
    fireEvent.change(screen.getByLabelText('Only the support desk sees this'), { target: { value: 'Look' } })
    fireEvent.change(screen.getByLabelText('Files'), { target: { files: [new File(['x'], 'secret.png', { type: 'image/png' })] } })
    fireEvent.click(screen.getByRole('button', { name: 'Reply to the firm' }))
    expect(screen.queryByText(/secret\.png/)).toBeNull() // it stays with the note
    fireEvent.click(screen.getByRole('button', { name: 'Private note' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save note' }))
    await waitFor(() => expect(post).toHaveBeenCalled())
    const form = vi.mocked(post).mock.calls[0][1] as FormData
    expect([form.get('note'), form.get('then'), (form.get('files') as File).name]).toEqual(['true', null, 'secret.png'])
    await new Promise((r) => setTimeout(r, 2200))
    expect(vi.mocked(get).mock.calls.some(([p]) => p.includes('typing'))).toBe(false)
  })

  it('lays out what came with a ticket, each failed request once', async () => {
    location.hash = '#/tickets/1001'
    render(<App />)
    expect(await screen.findByAltText('shot.png')).toHaveAttribute('src', '/admin-api/support/tickets/1001/files/p')
    expect(screen.getByRole('button', { name: 'Play screen.webm (3.0 MB)' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'Details (2 failures found)' }))
    expect(screen.getByText('Bank statement (PDF), stopped at page 14')).toBeInTheDocument()
    expect(screen.getByText('A rule refused it')).toBeInTheDocument()
    expect(screen.getByText('Chrome 143 on Windows')).toBeInTheDocument()
    expect(screen.getByText('/clients/c1/bank')).toBeInTheDocument()
    expect(screen.getAllByText(/Request id req-9/)).toHaveLength(1)
    expect(screen.getByText('422 balance_chain_broken')).toBeInTheDocument()
  })

  it('shows who has what, and gives a ticket to someone', async () => {
    location.hash = '#/incidents'
    render(<App />)
    fireEvent.change(await screen.findByLabelText('Assign #1001'), { target: { value: 'p2' } })
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin-api/support/tickets/1001/change', { assigned_to: 'p2' }))
    fireEvent.click(screen.getByRole('button', { name: 'Example Agent' }))
    expect(screen.getByRole('heading', { name: 'With Example Agent' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Assign #1001')).toBeNull()
  })

  it('adds a support person and shows their link once', async () => {
    role = 'owner'
    location.hash = '#/agents'
    vi.mocked(post).mockResolvedValue({ token: 'abc.def' } as never)
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add a person' }))
    fireEvent.change(screen.getByLabelText('Name, as firms will see it'), { target: { value: 'New Agent' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.test' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add and make the link' }))
    expect(await screen.findByText(/#\/set-password\/abc\.def$/)).toBeInTheDocument()
  })

  it('opens a password link without signing in', async () => {
    location.hash = '#/set-password/abc.def'
    vi.mocked(get).mockRejectedValue(new Error('signed out'))
    render(<App />)
    fireEvent.change(await screen.findByLabelText('New password'), { target: { value: 'one-long-password' } })
    fireEvent.change(screen.getByLabelText('The same again'), { target: { value: 'one-long-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/auth/reset/', { token: 'abc.def', password: 'one-long-password' }))
    expect(await screen.findByText('Password saved')).toBeInTheDocument()
  })

  it('puts our turn first, then the urgent, then the longest wait', () => {
    const list = [{ ...T, number: 1, state: 'waiting' as const, priority: 'urgent' as const, waiting_since: null }, { ...T, number: 2, waiting_since: ago(1) }, { ...T, number: 3, waiting_since: ago(9) }, { ...T, number: 4, priority: 'urgent' as const, waiting_since: ago(1) }]
    expect(byNeed(list).map((t) => t.number)).toEqual([4, 3, 2, 1])
    expect([span(59), span(7200), span(3 * 86400)]).toEqual(['1 min', '2 h', '3 days'])
  })
})
