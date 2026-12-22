// The GSTR-9C: the year's accounts against its GSTR-9. Made ready here, taken away as Excel and filed on the GST portal, since no provider sends
// one; the portal's acknowledgement is then written down here.

import { useQuery } from '@tanstack/react-query'
import { CheckCircle2 } from 'lucide-react'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { nineC, nineCExport, useNineCActions } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { formatDate } from '@/lib/format'
import { toast } from '@/lib/toast'
import { saveFile } from '@/platform/download'
import { useSession } from '@/session/session'
import { figuresOf } from './figures'
import { Lines } from './PortalReturn'
import { ReturnSheet } from './ReturnSheet'

const REASONS: [string, string][] = [['6', 'why table 5 differs, turnover'], ['8', 'why table 7 differs, taxable turnover'], ['10', 'why table 9 differs, tax'], ['13', 'why table 12 differs, credit'], ['15', 'why table 14 differs, credit on expenses']]

export function NineC({ clientId, registration, period }: { clientId: string; registration: string; period: string }) {
  const { can } = useSession()
  const query = useQuery(nineC(clientId, registration, period))
  const { keep, filed } = useNineCActions(clientId, registration, period)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [why, setWhy] = useState<Record<string, string>>({})
  const [ack, setAck] = useState('')
  const [day, setDay] = useState('')
  if (query.error) return <p className="text-muted-foreground">GSTR-9C: {messageOf(query.error)}</p>
  const s = query.data
  if (!s) return null
  const done = !!s.ack_num
  const canType = can('gst.prepare') && !done
  const typing = Object.keys(edits).length + Object.keys(why).length > 0
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const reason = (table: string, n: number) => why[`${table}|${n}`] ?? s.reasons[table]?.[n] ?? ''

  function save() {
    if (!s) return
    const rows = figuresOf(s.typed, edits, { belowNought: true })
    if (!rows) return void toast.error('Amounts are in rupees, like 1500 or -1500.50.')
    const reasons = Object.fromEntries(REASONS.map(([table]) => [table, [0, 1, 2].map((n) => reason(table, n).trim()).filter(Boolean)]))
    keep.mutate({ rows, reasons }, { onSuccess: () => { setEdits({}); setWhy({}); toast.success('Kept') }, onError: fail })
  }

  async function excel() {
    try {
      const { blob, filename } = await nineCExport(clientId, registration, period)
      await saveFile(filename ?? `gstr9c-${period}.xlsx`, blob)
    } catch (e) {
      fail(e)
    }
  }

  return (
    <section aria-label="GSTR-9C" className="grid gap-3 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">GSTR-9C for {period}: the accounts against the GSTR-9</h4>
        <Button size="sm" variant="outline" disabled={typing} onClick={() => void excel()}>Download as Excel</Button>
      </div>
      {done && (
        <p className="flex items-center gap-2">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden />
          Filed on the portal{s.filed_at ? ` ${formatDate(s.filed_at)}` : ''}. Acknowledgement {s.ack_num}.
        </p>
      )}
      {!done && <Lines lines={s.problems} label="Still to do in the GSTR-9C" bad />}
      <Lines lines={s.remarks} label="About the GSTR-9C" />
      <div className="grid gap-3 overflow-x-auto">
        <ReturnSheet title="GSTR-9C" rows={s.rows} canType={canType} edits={edits} setEdits={setEdits} />
      </div>
      <div className="grid gap-2">
        <h5 className="font-medium">Reasons for what does not agree</h5>
        {REASONS.map(([table, what]) => (
          <div key={table} className="flex flex-wrap items-center gap-2">
            <span className="w-80">Table {table}: {what}</span>
            {canType
              ? [0, 1, 2].map((n) => (
                  <Input key={n} aria-label={`Table ${table}, reason ${n + 1}`} placeholder={`Reason ${n + 1}`} maxLength={500} className="w-64" value={reason(table, n)} onChange={(e) => setWhy({ ...why, [`${table}|${n}`]: e.target.value })} />
                ))
              : <span>{s.reasons[table]?.join('; ') || '–'}</span>}
          </div>
        ))}
      </div>
      {typing && (
        <div className="flex gap-2">
          <Button size="sm" loading={keep.isPending} onClick={save}>Keep these figures</Button>
          <Button size="sm" variant="ghost" onClick={() => { setEdits({}); setWhy({}) }}>Put them back</Button>
        </div>
      )}
      {!done && can('gst.sign_off') && (
        <form
          className="flex flex-wrap items-end gap-2 border-t border-border-strong pt-3"
          onSubmit={(e) => { e.preventDefault(); filed.mutate({ ack_num: ack.trim(), filed_on: day }, { onSuccess: () => void toast.success('Written down'), onError: fail }) }}
        >
          <p className="basis-full">{s.gstr9_filed ? 'Once it is filed on the portal, write down what the portal gave.' : 'The GSTR-9 is filed first. This one can be written down after that.'}</p>
          <Input aria-label="GSTR-9C acknowledgement number" placeholder="Acknowledgement number" maxLength={15} className="w-56" value={ack} onChange={(e) => setAck(e.target.value.toUpperCase())} />
          <Input aria-label="Filed on" type="date" className="w-44" value={day} onChange={(e) => setDay(e.target.value)} />
          <Button size="sm" type="submit" loading={filed.isPending} disabled={!s.gstr9_filed || ack.trim().length !== 15 || !day || typing}>It is filed</Button>
        </form>
      )}
    </section>
  )
}
