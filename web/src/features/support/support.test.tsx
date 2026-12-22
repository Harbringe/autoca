import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { noteFailure, notePage } from '@/lib/trail'
import { addFiles, clearDraft, editDraft, forgetDrafts, startRecording, stopRecording } from './drafts'
import { FilePicker } from './Files'
import { SupportScreen } from './SupportScreen'
import { SupportWatch } from './SupportWatch'
import { TicketScreen } from './TicketScreen'
import { sentAlong } from './words'

const { get, post, navigate } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), navigate: vi.fn() }))
vi.mock('@/api/client', () => ({ api: {}, raw: { get, post } }))
vi.mock('@tanstack/react-router', () => ({ Link: ({ children }: { children: ReactNode }) => <a href="#t">{children}</a>, useNavigate: () => navigate, useParams: () => ({}), useRouterState: () => '/support' }))

const ROW = { number: 1001, subject: 'Cannot upload', topic: 'problem', state: 'waiting', from_name: 'Example Person', is_mine: true, created_at: '2026-12-20T10:00:00Z', updated_at: '2026-12-21T10:00:00Z', unread: true }
const show = (what: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{what}</QueryClientProvider>)
beforeEach(() => {
  get.mockReset()
  post.mockReset().mockResolvedValue({ number: 1002 })
  forgetDrafts()
})

const SAID = { id: 2, at: ROW.updated_at, kind: 'reply', from_firm: false, who: 'Example Agent', text: 'Which bank?', files: [{ id: 'p', name: 'shot.png', size: 2048, kind: 'image' }] }
/** The ticket and what the page asks about it; ``entries`` can grow while the page is open. */
const serve = (entries: object[], typing = false) => get.mockImplementation((path: string) => Promise.resolve(path.endsWith('/live/') ? { stamp: String(entries.length), here: 'Example Agent', typing } : path.endsWith('/1001/') ? { ...ROW, details: { page: '/clients/c1' }, entries: [...entries] } : { tickets: [ROW] }))
URL.createObjectURL = () => 'blob:x'
URL.revokeObjectURL = () => {}

it('says which ticket has a new answer', async () => {
  get.mockResolvedValue({ tickets: [ROW] })
  show(<SupportScreen />)
  expect(await screen.findByText('Cannot upload')).toBeInTheDocument()
  expect(screen.getByText(/new answer/)).toBeInTheDocument()
  expect(screen.getByText('Waiting for you')).toBeInTheDocument()
  expect(screen.queryByText('Asked by')).toBeNull()
})

it('sends a question once it has a subject and some words, then opens it', async () => {
  get.mockResolvedValue({ tickets: [] })
  show(<SupportScreen />)
  fireEvent.click(await screen.findByRole('button', { name: 'Ask for help' }))
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('In a few words'), { target: { value: 'Stuck ' } })
  fireEvent.change(screen.getByLabelText('What happened?'), { target: { value: 'It stops' } })
  fireEvent.click(screen.getByLabelText(/cannot carry on/))
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/support/tickets/', expect.objectContaining({ subject: 'Stuck', topic: 'problem', text: 'It stops', stuck: true })))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/support/$number', params: { number: '1002' } }))
})

it('shows the conversation, sends a reply, and keeps the words when sending fails', async () => {
  serve([SAID])
  show(<TicketScreen number={1001} />)
  expect(await screen.findByText('Which bank?')).toBeInTheDocument()
  const box = screen.getByLabelText('Your message')
  fireEvent.change(box, { target: { value: 'The usual one' } })
  post.mockRejectedValueOnce(new Error('offline'))
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/support/tickets/1001/reply/', { text: 'The usual one' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled())
  expect(box).toHaveValue('The usual one')
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(box).toHaveValue(''))
})

it('shows a new answer by itself, and says when support is writing', async () => {
  const entries: object[] = [SAID]
  serve(entries, true)
  show(<TicketScreen number={1001} />)
  expect(await screen.findByText('Example Agent is writing…')).toBeInTheDocument()
  expect(screen.getByAltText('shot.png')).toHaveAttribute('src', expect.stringMatching(/\/api\/v1\/support\/tickets\/1001\/files\/p\/$/))
  entries.push({ ...SAID, id: 3, text: 'Found it', files: [] })
  expect(await screen.findByText('Found it', {}, { timeout: 4000 })).toBeInTheDocument()
})

it('sends a pasted screenshot without needing words', async () => {
  serve([SAID])
  show(<TicketScreen number={1001} />)
  fireEvent.paste(await screen.findByLabelText('Your message'), { clipboardData: { files: [new File(['x'], 'image.png', { type: 'image/png' })] } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect((post.mock.calls[0]![1] as FormData).getAll('files')).toHaveLength(1)
  await waitFor(() => expect(screen.queryByText('image.png')).toBeNull())
})

it('sends along the page before Support and what failed, and shows it first', async () => {
  get.mockResolvedValue({ tickets: [] })
  notePage('/clients/c1/bank')
  notePage('/support')
  noteFailure({ method: 'POST', path: '/api/v1/x/', status: 422, code: 'balance_chain_broken', id: 'r1' })
  show(<SupportScreen />)
  fireEvent.click(await screen.findByRole('button', { name: 'Ask for help' }))
  expect(screen.getByText('/api/v1/x/: refused (422)')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('In a few words'), { target: { value: 'Stuck' } })
  fireEvent.change(screen.getByLabelText('What happened?'), { target: { value: 'It stops' } })
  fireEvent.change(screen.getByLabelText('Does it happen every time?'), { target: { value: 'Sometimes' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0]![1].details).toMatchObject({ page: '/clients/c1/bank', often: 'Sometimes', failures: [{ id: 'r1', code: 'balance_chain_broken' }] })
  expect(sentAlong({ page: '/a', steps: '' }).map(([k]) => k)).toEqual(['Page you were on'])
})

it('keeps what was written while the screen is recorded elsewhere, and brings the recording back to it', async () => {
  get.mockResolvedValue({ tickets: [] })
  const ended = vi.fn()
  class Recorder {
    static isTypeSupported = () => true
    state = 'recording'
    ondataavailable: (e: { data: Blob }) => void = () => {}
    onstop = () => {}
    start() {}
    stop() { this.state = 'inactive'; this.ondataavailable({ data: new Blob(['film']) }); this.onstop() }
  }
  vi.stubGlobal('MediaRecorder', Recorder)
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getDisplayMedia: async () => ({ getTracks: () => [{ stop: ended }], getVideoTracks: () => [{ addEventListener: () => {} }] }) } })
  const page = show(<><SupportScreen /><SupportWatch /></>)
  fireEvent.click(await screen.findByRole('button', { name: 'Ask for help' }))
  fireEvent.change(screen.getByLabelText('In a few words'), { target: { value: 'Half written' } })
  fireEvent.click(screen.getByRole('button', { name: 'Record screen' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Stop and attach' }))
  expect(await screen.findByLabelText('In a few words')).toHaveValue('Half written')
  expect(screen.getByText('screen-recording.webm')).toBeInTheDocument()
  expect(ended).toHaveBeenCalled()
  // Signing out leaves nothing for the next person.
  void startRecording('ask', () => {})
  page.unmount()
  stopRecording()
  clearDraft(1)
  show(<SupportScreen />)
  await screen.findByRole('button', { name: 'Ask for help' })
  expect(screen.queryByText('screen-recording.webm')).toBeNull()
  vi.unstubAllGlobals()
})

it('says beside the form why a file cannot go, and stops saying it once something changes', () => {
  addFiles(5, [Object.defineProperty(new File(['x'], 'big.png', { type: 'image/png' }), 'size', { value: 11 * 1024 * 1024 })])
  render(<FilePicker at={5} back={() => {}} />)
  expect(screen.getByRole('alert')).toHaveTextContent('big.png is too large. The most is 10 MB.')
  act(() => editDraft(5, { text: 'a' }))
  expect(screen.queryByRole('alert')).toBeNull()
})
