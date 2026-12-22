// One line of the sales reconciliation, both sides, and what the person decides about it. Only what the server says applies is offered.

import { useState } from 'react'
import { messageOf } from '@/api/errors'
import type { SalesDecisionKind, SalesLine } from '@/api/queries/gstSales'
import { Money } from '@/components/ca/Money'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/controls'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { formatDateTime } from '@/lib/format'
import { toast } from '@/lib/toast'
import { DECISION, STATUS_LABEL } from './sales'

const HEADS = [['taxable', 'Taxable value'], ['igst', 'IGST'], ['cgst', 'CGST'], ['sgst', 'SGST'], ['cess', 'Cess']] as const

export function SalesDecision({ line, ours, theirs, canDecide, busy, editLabel, onEdit, onDecide, onClose }: {
  line: SalesLine
  ours: string
  theirs: string
  canDecide: boolean
  busy: boolean
  /** Correcting our side of it in the books; blank where that is not offered. */
  editLabel?: string
  onEdit?: () => void
  /** Rejects with the server's error; the dialog shows it and stays open. */
  onDecide: (kind: SalesDecisionKind, note: string) => Promise<unknown>
  onClose: () => void
}) {
  const options: SalesDecisionKind[] = [...line.kinds, 'note']
  const [kind, setKind] = useState<SalesDecisionKind | ''>(line.decision?.kind ?? (options.length === 1 ? 'note' : ''))
  const [note, setNote] = useState('')
  const [problem, setProblem] = useState('')

  async function save() {
    if (!kind) return setProblem('Choose what to do.')
    if (kind === 'note' && !note.trim()) return setProblem('Write the note.')
    setProblem('')
    try {
      await onDecide(kind, note.trim())
      toast.success(kind === 'note' ? 'Note saved' : `Saved: ${DECISION[kind].label}`)
      onClose()
    } catch (e) {
      setProblem(messageOf(e))
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-w-2xl" aria-describedby="sales-line-about">
        <DialogHeader>
          <DialogTitle>{line.what}</DialogTitle>
          <DialogDescription id="sales-line-about">{[STATUS_LABEL[line.status], line.party, (line.portal ?? line.ours)?.gstin].filter(Boolean).join(' · ')}</DialogDescription>
        </DialogHeader>
        <div className="overflow-x-auto rounded-lg border">
          <table className="report-grid w-full text-left text-sm" aria-label="Both sides, in rupees">
            <thead className="border-b bg-surface-2 text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-semibold">Amount</th>
                <th scope="col" className="px-3 py-2 text-right font-semibold">{ours} ₹</th>
                <th scope="col" className="px-3 py-2 text-right font-semibold">{theirs} ₹</th>
              </tr>
            </thead>
            <tbody>
              {HEADS.map(([head, label]) => (
                <tr key={head} className="border-b last:border-b-0">
                  <th scope="row" className="px-3 py-1.5 font-normal text-muted-foreground">{label}</th>
                  <td className="num px-3 py-1.5 text-right">{line.ours ? <Money paise={line.ours[head]} symbol={false} /> : '–'}</td>
                  <td className="num px-3 py-1.5 text-right">{line.portal ? <Money paise={line.portal[head]} symbol={false} /> : '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="grid gap-1.5 text-sm">
          {[...line.differences, line.cause].filter(Boolean).map((text) => (
            <p key={text}>{text}</p>
          ))}
          {line.action && <p className="text-muted-foreground">{line.action}</p>}
          {line.decision_stale && <p className="text-warning">The figures have changed since this was decided, so it needs deciding again.</p>}
          {line.decision && (
            <p>
              <Badge tone={line.needs_decision ? 'attention' : 'done'}>{DECISION[line.decision.kind].label}</Badge> <span className="num text-muted-foreground">{formatDateTime(line.decision.at)}</span>
              {line.decision.note && ` “${line.decision.note}”`}
            </p>
          )}
          {line.remark && <p>Note: “{line.remark}”</p>}
          {editLabel && <p className="flex items-center gap-2">Our side wrong? <Button size="sm" variant="secondary" onClick={onEdit}>{editLabel}</Button></p>}
          {!editLabel && line.group === 'total' && line.needs_decision && <p className="text-muted-foreground">This is one total of many sales. Correct the sale itself under Purchases &amp; Sales, and this follows.</p>}
        </div>
        {canDecide ? (
          <form
            className="grid gap-3" noValidate
            onSubmit={(e) => {
              e.preventDefault()
              void save()
            }}
          >
            <fieldset className="grid gap-1.5">
              <legend className="mb-1 text-[13px] font-medium text-heading">What do you want to do?</legend>
              {options.map((option) => (
                <label key={option} className="flex cursor-pointer items-start gap-2.5 rounded-md border p-2.5 text-sm has-[:checked]:border-primary has-[:checked]:bg-accent">
                  <input type="radio" name="sales-decision" value={option} checked={kind === option} onChange={() => setKind(option)} className="mt-0.5 size-4 accent-[var(--primary)]" />
                  <span>
                    <span className="font-medium">{DECISION[option].label}</span>
                    <span className="block text-[13px] text-muted-foreground">{DECISION[option].hint}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <Field label={kind === 'note' ? 'Note' : 'Note (optional)'} hint="Kept for good, and shown to whoever signs the period off.">
              {(props) => <Textarea {...props} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />}
            </Field>
            {problem && (
              <p role="alert" className="text-sm text-destructive">
                {problem}
              </p>
            )}
            <DialogFooter>
              <Button variant="ghost" onClick={onClose} disabled={busy}>
                Cancel
              </Button>
              <Button type="submit" loading={busy}>
                Save
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <DialogFooter>
            <Button variant="secondary" onClick={onClose}>
              Close
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  )
}
