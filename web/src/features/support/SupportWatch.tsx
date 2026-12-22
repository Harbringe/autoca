// What support needs from every page: the trail a ticket carries, word that an answer has come, and the bar shown while recording.

import { useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import { tickets } from '@/api/queries/support'
import { Button } from '@/components/ui/button'
import { toast } from '@/lib/toast'
import { forgetTrail, notePage } from '@/lib/trail'
import { discardRecording, forgetDrafts, LONGEST_SECONDS, stopRecording, useDrafts } from './drafts'

export function SupportWatch() {
  const path = useRouterState({ select: (s) => s.location.pathname })
  useEffect(() => notePage(path), [path])
  // The shell goes away when the person signs out.
  useEffect(() => () => { forgetTrail(); forgetDrafts() }, [])

  const list = useQuery(tickets()).data
  const known = useRef<Set<number> | null>(null)
  useEffect(() => {
    if (!list) return
    const unread = list.filter((t) => t.unread)
    if (known.current) for (const t of unread) if (!known.current.has(t.number) && path !== `/support/${t.number}`) toast.info(`Support answered: ${t.subject}`, { description: 'Open Support to read it.' })
    known.current = new Set(unread.map((t) => t.number))
  }, [list, path])

  const { recording } = useDrafts()
  return recording && <RecordingBar since={recording.since} />
}

function RecordingBar({ since }: { since: number }) {
  const [now, setNow] = useState(since)
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(timer)
  }, [])
  const s = Math.max(0, Math.floor((now - since) / 1000))
  return (
    <div role="region" aria-label="Screen recording" className="no-print fixed inset-x-0 bottom-4 z-50 mx-auto flex w-fit max-w-[calc(100%-2rem)] flex-wrap items-center gap-3 rounded-lg border bg-card px-4 py-2.5 text-sm shadow-lg">
      <span aria-hidden className="size-2.5 rounded-full bg-destructive" />
      <span><b>Recording</b> <span className="tabular-nums">{Math.floor(s / 60)}:{String(s % 60).padStart(2, '0')}</span> of {LONGEST_SECONDS / 60}:00</span>
      <span className="text-muted-foreground max-md:hidden">Go to the page and show us the problem.</span>
      <Button size="sm" onClick={stopRecording}>Stop and attach</Button>
      <Button size="sm" variant="outline" onClick={discardRecording}>Discard</Button>
    </div>
  )
}
