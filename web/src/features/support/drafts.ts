// What a person is writing to support, and the screen recording they are making for it.
//
// Kept outside the screens: to show a fault they have to leave the form and go to where it happens, and must come back to
// what they had written with the recording attached.

import { useSyncExternalStore } from 'react'
import { toast } from '@/lib/toast'
import type { TicketTopic } from '@/api/queries/support'

export interface Draft {
  text: string
  files: File[]
  subject: string
  topic: TicketTopic
  stuck: boolean
  steps: string
  expected: string
  often: string
  where: string
  /** Why it could not be sent. Said beside the words it is about, and gone with the next change. */
  problem: string
}
/** A ticket's number, or the form for a new one. */
export type DraftKey = number | 'ask'

interface State {
  asking: boolean
  drafts: Partial<Record<DraftKey, Draft>>
  recording: { since: number } | null
}

const EMPTY: Draft = { text: '', files: [], subject: '', topic: 'problem', stuck: false, steps: '', expected: '', often: '', where: '', problem: '' }
const NONE: State = { asking: false, drafts: {}, recording: null }
let state = NONE
const listeners = new Set<() => void>()
const emit = (next: Partial<State>) => {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}
const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => listeners.delete(l)
}

export const useDrafts = () => useSyncExternalStore(subscribe, () => state)
export const useDraft = (key: DraftKey): Draft => useDrafts().drafts[key] ?? EMPTY
export const setAsking = (asking: boolean) => emit({ asking })
export const editDraft = (key: DraftKey, change: Partial<Draft>) => emit({ drafts: { ...state.drafts, [key]: { ...(state.drafts[key] ?? EMPTY), problem: '', ...change } } })
export function clearDraft(key: DraftKey): void {
  const { [key]: _, ...drafts } = state.drafts
  emit({ drafts })
}

const MB = 1024 * 1024
export const MAX_FILES = 5
const most = (file: File) => (file.type.startsWith('image/') ? 10 : file.type.startsWith('video/') ? 50 : 25)
export const sizeOf = (bytes: number) => (bytes < MB ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / MB).toFixed(1)} MB`)

export function addFiles(key: DraftKey, files: File[]): void {
  const have = (state.drafts[key] ?? EMPTY).files
  let problem = ''
  const fit = files.filter((f) => {
    if (f.size <= most(f) * MB) return true
    problem = `${f.name} is too large. The most is ${most(f)} MB.`
    return false
  })
  if (have.length + fit.length > MAX_FILES) problem = `Send up to ${MAX_FILES} files at a time.`
  editDraft(key, { files: [...have, ...fit].slice(0, MAX_FILES), problem })
}

// --- recording the screen

export const LONGEST_SECONDS = 180
const LARGEST = 45 * MB
let recorder: MediaRecorder | null = null
let thrownAway = false

export const canRecord = () => typeof MediaRecorder !== 'undefined' && typeof navigator.mediaDevices?.getDisplayMedia === 'function'

/** Asks the browser what to share, then records until stopped. Pictures only: the microphone is never asked for. */
export async function startRecording(key: DraftKey, back: () => void): Promise<boolean> {
  if (recorder) return false
  let stream: MediaStream
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 12 }, audio: false })
  } catch (e) {
    if ((e as Error).name !== 'NotAllowedError') toast.error('This browser could not record the screen. Send a screenshot instead.')
    return false
  }
  const type = ['video/webm;codecs=vp9', 'video/webm', 'video/mp4'].find((t) => MediaRecorder.isTypeSupported(t))
  const made = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: 1_200_000 })
  const parts: Blob[] = []
  let size = 0
  recorder = made
  thrownAway = false
  const stop = () => made.state !== 'inactive' && made.stop()
  const timer = setTimeout(stop, LONGEST_SECONDS * 1000)
  made.ondataavailable = (e) => {
    parts.push(e.data)
    size += e.data.size
    if (size > LARGEST) stop()
  }
  made.onstop = () => {
    clearTimeout(timer)
    stream.getTracks().forEach((t) => t.stop())
    recorder = null
    emit({ recording: null })
    if (thrownAway) return
    const kind = (type ?? made.mimeType).split(';')[0] || 'video/webm'
    addFiles(key, [new File(parts, `screen-recording.${kind.endsWith('mp4') ? 'mp4' : 'webm'}`, { type: kind })])
    back()
  }
  // The browser's own "Stop sharing" button.
  stream.getVideoTracks()[0]?.addEventListener('ended', stop)
  made.start(1000)
  emit({ recording: { since: Date.now() } })
  return true
}

export const stopRecording = () => recorder?.stop()
export function discardRecording(): void {
  thrownAway = true
  recorder?.stop()
}

/** Someone else may sign in next. */
export function forgetDrafts(): void {
  discardRecording()
  emit(NONE)
}
