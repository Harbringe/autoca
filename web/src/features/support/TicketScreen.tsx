import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useLayoutEffect, useRef } from 'react'
import { messageOf } from '@/api/errors'
import { askLive, ticket, tickets, useAnswer } from '@/api/queries/support'
import { ErrorState, PageHeader } from '@/components/ca/Page'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/controls'
import { Field } from '@/components/ui/field'
import { formatDateTime } from '@/lib/format'
import { usePageTitle } from '@/lib/title'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { clearDraft, editDraft, useDraft } from './drafts'
import { FilePicker, SentFiles, takesFiles } from './Files'
import { useLive } from './useLive'
import { SentAlong, StateBadge } from './words'

export function TicketScreen({ number }: { number: number }) {
  const one = useQuery(ticket(number))
  const client = useQueryClient()
  const navigate = useNavigate()
  const answer = useAnswer(number)
  const draft = useDraft(number)
  const t = one.data
  // Opening it is what marks an answer read, so the list and the dot on the rail are asked again after it.
  const refresh = () => void one.refetch().then(() => client.invalidateQueries({ queryKey: tickets().queryKey }))
  const live = useLive((doing) => askLive(number, doing), refresh, draft.text)
  usePageTitle(live.news ? 'New message' : (t?.subject ?? 'Support'))

  // Kept at the newest message, unless the person has scrolled up to read.
  const story = useRef<HTMLOListElement>(null)
  const atEnd = useRef(true)
  const count = t?.entries.length
  useLayoutEffect(() => {
    if (atEnd.current && story.current) story.current.scrollTop = story.current.scrollHeight
  }, [count, live.typing])

  if (one.error && !t) return <ErrorState error={one.error} retry={() => void one.refetch()} />
  if (!t) return <div className="skeleton h-64 rounded-lg" aria-busy="true" aria-label="Loading the ticket" />

  const ready = draft.text.trim() !== '' || draft.files.length > 0
  async function send(said: { text: string; files: File[] } | null) {
    if (answer.isPending) return
    try {
      atEnd.current = true
      await answer.mutateAsync(said)
      if (said) clearDraft(number)
      else toast.success('Marked as resolved.')
    } catch (e) {
      if (said) editDraft(number, { problem: messageOf(e) })
      else toast.error(messageOf(e))
    }
  }
  const reply = () => void (ready && send({ text: draft.text.trim(), files: draft.files }))
  const done = t.state === 'resolved'
  return (
    <div className="grid max-w-3xl gap-4">
      <Link to="/support" className="w-fit text-sm font-medium text-link underline-offset-4 hover:underline">All tickets</Link>
      <PageHeader
        title={t.subject}
        description={<>Ticket #{t.number}, asked by {t.is_mine ? 'you' : t.from_name} on {formatDateTime(t.created_at)}</>}
        actions={<><StateBadge state={t.state} />{!done && <Button variant="outline" size="sm" disabled={answer.isPending} onClick={() => void send(null)}>This is settled</Button>}</>}
        className="mb-0"
      />
      <ol
        ref={story}
        role="log"
        aria-label="Conversation"
        tabIndex={0}
        className="flex max-h-[max(16rem,calc(100dvh-33rem))] flex-col gap-3 overflow-y-auto overscroll-contain"
        onScroll={(e) => { const box = e.currentTarget; atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80 }}
      >
        {t.entries.map((e) =>
          e.kind === 'state' ? (
            <li key={e.id} className="text-center text-xs text-muted-foreground">{e.who}: {e.text}, {formatDateTime(e.at)}</li>
          ) : (
            <li key={e.id} className={cn('w-fit min-w-[min(20rem,100%)] max-w-[90%] rounded-lg border px-4 py-3', e.from_firm ? 'self-end bg-card' : 'border-transparent bg-info-bg')}>
              <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
                <span className="text-sm font-semibold text-heading">{e.who}</span>
                {!e.from_firm && <span>AutoCA support</span>}
                <span>{formatDateTime(e.at)}</span>
              </div>
              {e.text && <p className="mt-1 whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{e.text}</p>}
              <SentFiles number={number} files={e.files} />
            </li>
          ),
        )}
      </ol>
      <p role="status" className="min-h-5 text-xs text-muted-foreground">{live.here && (live.typing ? `${live.here} is writing…` : `${live.here} is here now`)}</p>
      <form onSubmit={(e) => { e.preventDefault(); reply() }} className="grid gap-3 rounded-lg border bg-card p-4" {...takesFiles(number)}>
        <Field label={done ? 'Not settled after all? Write here and it opens again' : 'Your message'}>
          {(p) => (
            <Textarea
              {...p}
              rows={2}
              maxLength={10_000}
              value={draft.text}
              readOnly={answer.isPending}
              onChange={(e) => editDraft(number, { text: e.target.value })}
              onKeyDown={(e) => {
                // On a phone Enter is the only way to start a new line.
                if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing || !window.matchMedia?.('(pointer: fine)').matches) return
                e.preventDefault()
                reply()
              }}
            />
          )}
        </Field>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <FilePicker at={number} back={() => void navigate({ to: '/support/$number', params: { number: String(number) } })} />
          <Button type="submit" disabled={!ready} loading={answer.isPending}>Send</Button>
        </div>
      </form>
      <SentAlong title="Details sent with this ticket" details={t.details} />
    </div>
  )
}
