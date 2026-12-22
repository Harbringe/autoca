// Asking AutoCA's support for help. Plain views on the server (platform_admin/firm_support.py), so the shapes are written here.

import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import { API_BASE } from '@/platform/env'
import { V1 } from './clients'

export type TicketState = 'open' | 'waiting' | 'resolved'
export type TicketTopic = 'problem' | 'question' | 'billing' | 'request'
export interface Ticket {
  number: number
  subject: string
  topic: TicketTopic
  state: TicketState
  from_name: string
  is_mine: boolean
  created_at: string
  updated_at: string
  /** Support answered the person who asked, and they have not opened it since. */
  unread: boolean
}
export interface SentFile {
  id: string
  name: string
  size: number
  kind: 'image' | 'video' | 'file'
}
/** What went along with the question so that support can find the fault. */
export interface Details {
  steps?: string
  expected?: string
  often?: string
  where?: string
  page?: string
  [more: string]: unknown
}
export interface TicketDetail extends Ticket {
  details: Details
  entries: { id: number; at: string; kind: 'reply' | 'state'; from_firm: boolean; who: string; text: string; files: SentFile[] }[]
}
export interface Live {
  /** Changes whenever there is something new to load. */
  stamp: string
  here: string | null
  typing: boolean
}
export interface NewTicket {
  subject: string
  topic: TicketTopic
  text: string
  stuck: boolean
  details: Details
  files: File[]
}

const BASE = `${V1}/support/tickets/`
const KEY = ['support'] as const

export const tickets = () =>
  queryOptions({
    queryKey: [...KEY, 'list'],
    queryFn: async () => (await raw.get<{ tickets: Ticket[] }>(BASE)).tickets,
    staleTime: 30_000,
    // While something is being talked about an answer should show itself soon; otherwise there is little to ask for.
    refetchInterval: (query) => (query.state.data?.some((t) => t.is_mine && t.state !== 'resolved') ? 10_000 : 120_000),
    refetchIntervalInBackground: false,
  })

export const ticket = (number: number) => queryOptions({ queryKey: [...KEY, 'one', number], queryFn: () => raw.get<TicketDetail>(`${BASE}${number}/`) })
export const askLive = (number: number, doing: string) => raw.get<Live>(`${BASE}${number}/live/`, { doing })
export const fileUrl = (number: number, id: string) => `${API_BASE}${BASE}${number}/files/${id}/`

/** Plain JSON, or a form when files go with it. */
function packed(body: Record<string, unknown>, files: File[]): unknown {
  if (!files.length) return body
  const form = new FormData()
  for (const [key, value] of Object.entries(body)) form.set(key, typeof value === 'object' ? JSON.stringify(value) : String(value))
  for (const file of files) form.append('files', file)
  return form
}

export function useAsk() {
  const client = useQueryClient()
  return useMutation({ mutationFn: ({ files, ...body }: NewTicket) => raw.post<{ number: number }>(BASE, packed(body, files)), onSuccess: () => client.invalidateQueries({ queryKey: KEY }) })
}

export function useAnswer(number: number) {
  const client = useQueryClient()
  return useMutation({
    /** Words send a reply; null says the matter is settled. */
    mutationFn: (said: { text: string; files: File[] } | null) => raw.post(`${BASE}${number}/${said ? 'reply' : 'resolve'}/`, said ? packed({ text: said.text }, said.files) : {}),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
