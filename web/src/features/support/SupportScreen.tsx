// Asking for help, and what became of it. A person sees what they asked; a firm administrator sees what everyone asked.

import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import type { FormEvent } from 'react'
import { messageOf } from '@/api/errors'
import { tickets, useAsk, type TicketTopic } from '@/api/queries/support'
import { EmptyState, ErrorState, PageHeader } from '@/components/ca/Page'
import { Button } from '@/components/ui/button'
import { Checkbox, Select, tbl, Textarea } from '@/components/ui/controls'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { formatDateTime } from '@/lib/format'
import { usePageTitle } from '@/lib/title'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { trail } from '@/lib/trail'
import { clearDraft, editDraft, setAsking, useDraft, useDrafts, type Draft } from './drafts'
import { FilePicker, takesFiles } from './Files'
import { OFTEN, SentAlong, StateBadge, TOPICS } from './words'

export function SupportScreen() {
  usePageTitle('Support')
  const list = useQuery(tickets())
  const { asking } = useDrafts()
  const rows = list.data ?? []
  const others = rows.some((t) => !t.is_mine)
  return (
    <div className="grid gap-4">
      <PageHeader title="Support" description="Ask us anything about AutoCA. Answers appear here." actions={<Button onClick={() => setAsking(true)}>Ask for help</Button>} className="mb-0" />
      {list.error ? (
        <ErrorState error={list.error} retry={() => void list.refetch()} />
      ) : list.isPending ? (
        <div className="skeleton h-40 rounded-lg" aria-busy="true" aria-label="Loading tickets" />
      ) : rows.length === 0 ? (
        <EmptyState title="You have not asked anything yet">If something is not working or is not clear, tell us and we will answer here.</EmptyState>
      ) : (
        <div className={tbl.wrap}>
          <table className={tbl.table}>
            <caption className="sr-only">Support tickets</caption>
            <thead className={tbl.head}>
              <tr>
                <th className={tbl.th}>What you asked</th>
                {others && <th className={cn(tbl.th, 'max-sm:hidden')}>Asked by</th>}
                <th className={tbl.th}>Status</th>
                <th className={cn(tbl.th, 'max-sm:hidden')}>Last message</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t) => (
                <tr key={t.number} className={tbl.row}>
                  <td className={cn(tbl.td, 'py-2')}>
                    <Link to="/support/$number" params={{ number: String(t.number) }} className={cn('text-link underline-offset-4 hover:underline', t.unread ? 'font-semibold' : 'font-medium')}>
                      {t.subject}
                    </Link>
                    <div className="text-xs text-muted-foreground">
                      #{t.number}
                      {t.unread && <span className="font-semibold text-foreground">, new answer</span>}
                    </div>
                  </td>
                  {others && <td className={cn(tbl.td, 'max-sm:hidden')}>{t.from_name}</td>}
                  <td className={tbl.td}><StateBadge state={t.state} /></td>
                  <td className={cn(tbl.td, 'whitespace-nowrap max-sm:hidden')}>{formatDateTime(t.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {asking && <AskDialog />}
    </div>
  )
}

function AskDialog() {
  const ask = useAsk()
  const navigate = useNavigate()
  const d = useDraft('ask')
  const edit = (change: Partial<Draft>) => editDraft('ask', change)
  const problem = d.topic === 'problem'
  const ready = d.subject.trim() !== '' && d.text.trim() !== ''
  const about = problem ? { steps: d.steps.trim(), expected: d.expected.trim(), often: d.often, where: d.where.trim() } : {}
  const details = { ...about, ...trail() }
  async function send(event: FormEvent) {
    event.preventDefault()
    if (!ready || ask.isPending) return
    try {
      const { number } = await ask.mutateAsync({ subject: d.subject.trim(), topic: d.topic, text: d.text.trim(), stuck: d.stuck, details, files: d.files })
      toast.success(`Sent. Your ticket is #${number}.`)
      setAsking(false)
      clearDraft('ask')
      void navigate({ to: '/support/$number', params: { number: String(number) } })
    } catch (e) {
      edit({ problem: messageOf(e) })
    }
  }
  return (
    <Dialog open onOpenChange={(open) => !open && setAsking(false)}>
      <DialogContent className="sm:max-w-xl">
        <form onSubmit={(e) => void send(e)} className="grid gap-4" {...takesFiles('ask')}>
          <DialogHeader>
            <DialogTitle>Ask for help</DialogTitle>
            <DialogDescription>You, your firm’s administrators and AutoCA support can see this. Support cannot open your clients’ books, but can see what is in a picture or recording you send.</DialogDescription>
          </DialogHeader>
          <Field label="What is it about?">
            {(p) => (
              <Select {...p} value={d.topic} onChange={(e) => edit({ topic: e.target.value as TicketTopic })}>
                {Object.entries(TOPICS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </Select>
            )}
          </Field>
          <Field label="In a few words">{(p) => <Input {...p} maxLength={160} value={d.subject} onChange={(e) => edit({ subject: e.target.value })} placeholder={problem ? 'Statement upload stops at the last page' : undefined} />}</Field>
          <Field label={problem ? 'What happened?' : 'Tell us more'} hint={problem ? 'Copy any message you saw.' : undefined}>{(p) => <Textarea {...p} rows={problem ? 3 : 6} maxLength={10_000} value={d.text} onChange={(e) => edit({ text: e.target.value })} />}</Field>
          {problem && (
            <>
              <Field label="What were you doing just before?">{(p) => <Textarea {...p} rows={2} maxLength={2000} value={d.steps} onChange={(e) => edit({ steps: e.target.value })} placeholder="Opened Bank, chose the PDF, pressed Upload" />}</Field>
              <Field label="What should have happened?">{(p) => <Input {...p} maxLength={1000} value={d.expected} onChange={(e) => edit({ expected: e.target.value })} />}</Field>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Does it happen every time?">
                  {(p) => (
                    <Select {...p} value={d.often} onChange={(e) => edit({ often: e.target.value })}>
                      <option value="">Choose</option>
                      {OFTEN.map((o) => <option key={o}>{o}</option>)}
                    </Select>
                  )}
                </Field>
                <Field label="Which client, file or entry?">{(p) => <Input {...p} maxLength={300} value={d.where} onChange={(e) => edit({ where: e.target.value })} />}</Field>
              </div>
            </>
          )}
          <FilePicker at="ask" onRecord={() => setAsking(false)} back={() => { setAsking(true); void navigate({ to: '/support' }) }} />
          <SentAlong title="What is sent with this" details={trail()}>These help us find the fault. Your role, and any of your own uploads that failed today, go too.</SentAlong>
          <Checkbox label="I cannot carry on working until this is fixed" checked={d.stuck} onChange={(e) => edit({ stuck: e.target.checked })} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setAsking(false)}>Cancel</Button>
            <Button type="submit" disabled={!ready} loading={ask.isPending}>Send</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
