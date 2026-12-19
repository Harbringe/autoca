// "These look like the same": the parties, products or ledgers kept twice, with one press to make them one. Says nothing when there are none.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { duplicates, useMerge, type Duplicate, type DuplicateKind } from '@/api/queries/duplicates'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Select } from '@/components/ui/controls'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { plural } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

const WORD: Record<DuplicateKind, string> = { party: 'party', item: 'stock item', ledger: 'ledger' }
const SHOWN = 5
const named = (r: Duplicate['keep']) => (r.note ? `${r.name} (${r.note.toLowerCase()})` : r.name)

export function SameCard({ clientId, kind }: { clientId: string; kind: DuplicateKind }) {
  const { can } = useSession()
  const allowed = can('ledger.manage') && can('journal.approve')
  const list = useQuery({ ...duplicates(clientId), enabled: allowed })
  const [asking, setAsking] = useState<Duplicate | null>(null)
  const [all, setAll] = useState(false)
  const found = (list.data ?? []).filter((d) => d.kind === kind)
  if (!allowed || found.length === 0) return null
  return (
    <Card className="grid gap-2 p-4">
      <h2 className="font-medium">These look like the same {WORD[kind]}</h2>
      <ul className="divide-y">
        {(all ? found : found.slice(0, SHOWN)).map((d) => (
          <li key={d.keep.id} className="flex flex-wrap items-center justify-between gap-3 py-2 text-sm">
            <span className="min-w-0">
              <span className="font-medium text-heading">{[d.keep, ...d.others].map(named).join('  ·  ')}</span>
              <span className="block text-muted-foreground">{d.why}</span>
            </span>
            <Button size="sm" variant="outline" onClick={() => setAsking(d)} aria-label={`Merge ${d.others.map((o) => o.name).join(', ')} and ${d.keep.name}`}>Merge</Button>
          </li>
        ))}
      </ul>
      {found.length > SHOWN && <Button size="sm" variant="ghost" className="w-fit" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${found.length}`}</Button>}
      {asking && <MergeDialog clientId={clientId} found={asking} onClose={() => setAsking(null)} />}
    </Card>
  )
}

function MergeDialog({ clientId, found, onClose }: { clientId: string; found: Duplicate; onClose: () => void }) {
  const merge = useMerge(clientId)
  const records = [found.keep, ...found.others]
  const [keep, setKeep] = useState(found.keep.id)
  async function go() {
    try {
      const done = await merge.mutateAsync({ kind: found.kind, keep, others: records.filter((r) => r.id !== keep).map((r) => r.id) })
      toast.success(done.entries ? `Merged. ${plural(done.entries, 'entry', 'entries')} moved.` : 'Merged.')
      onClose()
    } catch (e) {
      toast.error(messageOf(e))
    }
  }
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Merge into one {WORD[found.kind]}?</DialogTitle>
          <DialogDescription>
            Everything booked on the others moves to the one you keep, and their names are remembered. Dates and amounts do not change. This cannot be undone with one press.
          </DialogDescription>
        </DialogHeader>
        <label className="grid gap-1.5 text-sm">
          Keep
          <Select value={keep} onChange={(e) => setKeep(e.target.value)}>
            {records.map((r) => <option key={r.id} value={r.id}>{named(r)}</option>)}
          </Select>
        </label>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Keep them apart</Button>
          <Button loading={merge.isPending} onClick={() => void go()}>Merge</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
