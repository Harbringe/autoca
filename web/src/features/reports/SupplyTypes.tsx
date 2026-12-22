// What kind of supply each sale is: export, SEZ, exempt, reverse charge, through an e-commerce operator, a debit note to a customer.
// It decides the table of the GSTR-1 and the row of the GSTR-3B. Nobody guesses it: a person says so here, for one sale or many.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import type { Gstr1 } from '@/api/queries/books'
import { supplyTypes, useSaySupplyType, type SupplyRow, type SupplyRows, type SupplySaid, type SupplyShow } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Checkbox, Select } from '@/components/ui/controls'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { formatDate, formatPaise, plural } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

const SHOW: [SupplyShow, string][] = [['untold', 'No tax, kind not said'], ['special', 'Already marked'], ['all', 'Every sale']]

export function SupplyTypes({ clientId, month, registration, data }: { clientId: string; month: string; registration: string; data: Gstr1 }) {
  const { can } = useSession()
  const [show, setShow] = useState<SupplyShow>('untold')
  const [q, setQ] = useState('')
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const [saying, setSaying] = useState(false)
  const query = useQuery(supplyTypes(clientId, month, registration, show, q.trim()))
  const found = query.data
  const rows = found?.rows ?? []
  const picked = rows.filter((r) => chosen.has(r.bill))
  const nameOf = (r: SupplyRow) =>
    [
      found?.supply_types.find((t) => t.code && t.code === r.supply_type)?.name,
      found?.ecommerce_roles.find((t) => t.code && t.code === r.ecommerce)?.name,
      r.note === 'D' ? 'Debit note' : '',
    ].filter(Boolean).join(', ') || (r.told ? 'Ordinary taxed sale' : 'Not said')

  return (
    <section aria-label="Kinds of supply" className="grid gap-2 rounded-md border border-line p-3">
      <h4 className="font-medium">Kinds of supply</h4>
      <p className={(found?.untold ?? 0) > 0 ? 'text-warning' : 'text-muted-foreground'}>
        {(found?.untold ?? 0) > 0
          ? `${plural(found?.untold ?? 0, 'sale')} without GST: say whether each is an export, exempt, reverse charge or something else. Until then it is in no table.`
          : 'Mark exports, SEZ, exempt, reverse-charge and e-commerce sales, and debit notes, so each goes in its own table.'}
      </p>
      {data.supply_type_problems?.map((said) => (
        <p key={said} className="text-destructive">{said}</p>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Select aria-label="Which sales" className="h-9 w-auto" value={show} onChange={(e) => { setShow(e.target.value as SupplyShow); setChosen(new Set()) }}>
          {SHOW.map(([code, name]) => (
            <option key={code} value={code}>{name}</option>
          ))}
        </Select>
        <Input aria-label="Find a sale" placeholder="Number or buyer" className="w-48" value={q} onChange={(e) => setQ(e.target.value)} />
        {can('ledger.manage') && rows.length > 0 && (
          <>
            <Button size="sm" variant="ghost" onClick={() => setChosen(new Set(picked.length === rows.length ? [] : rows.map((r) => r.bill)))}>
              {picked.length === rows.length ? 'Choose none' : 'Choose all shown'}
            </Button>
            <Button size="sm" disabled={picked.length === 0} onClick={() => setSaying(true)}>
              Say what {picked.length === 1 ? 'it is' : 'they are'}
            </Button>
          </>
        )}
      </div>
      {rows.length > 0 && (
        <ul className="grid max-h-72 gap-1 overflow-y-auto" aria-label="Sales">
          {rows.map((r) => (
            <li key={r.bill} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {can('ledger.manage') && (
                <Checkbox
                  aria-label={`Choose ${r.number}`} checked={chosen.has(r.bill)}
                  onChange={(e) => {
                    const next = new Set(chosen)
                    if (e.target.checked) next.add(r.bill)
                    else next.delete(r.bill)
                    setChosen(next)
                  }}
                />
              )}
              <span className="min-w-56">{r.number} · {formatDate(r.date)} · {r.party}</span>
              <span className="tabular-nums">{formatPaise(r.value_paise)}</span>
              <span className={r.told ? 'text-muted-foreground' : 'text-warning'}>{nameOf(r)}</span>
            </li>
          ))}
        </ul>
      )}
      {found && found.total > rows.length && <p className="text-muted-foreground">The first {rows.length} of {found.total}. Search to find the rest.</p>}
      {saying && found && picked.length > 0 && (
        <Say clientId={clientId} bills={picked} choices={found} onClose={() => setSaying(false)} onSaid={() => { setSaying(false); setChosen(new Set()) }} />
      )}
    </section>
  )
}

function Say({ clientId, bills, choices, onClose, onSaid }: { clientId: string; bills: SupplyRow[]; choices: SupplyRows; onClose: () => void; onSaid: () => void }) {
  const save = useSaySupplyType(clientId)
  const only = bills.length === 1 ? bills[0] : undefined
  const [problem, setProblem] = useState('')
  // Only what is changed here is sent, so marking many sales at once never wipes what one of them already says.
  const [said, setSaid] = useState<SupplySaid>({})
  const now = {
    supply_type: said.supply_type ?? only?.supply_type ?? '',
    buyer_rate: said.buyer_rate ?? (only?.buyer_rate != null ? String(only.buyer_rate) : ''),
    shipping_bill_no: said.shipping_bill_no ?? only?.shipping_bill_no ?? '',
    shipping_bill_date: said.shipping_bill_date ?? only?.shipping_bill_date ?? '',
    port_code: said.port_code ?? only?.port_code ?? '',
    ecommerce: said.ecommerce ?? only?.ecommerce ?? '',
    ecommerce_gstin: said.ecommerce_gstin ?? only?.ecommerce_gstin ?? '',
    is_debit_note: said.is_debit_note ?? only?.note === 'D',
  }
  const put = (change: SupplySaid) => setSaid({ ...said, ...change })

  async function submit() {
    setProblem('')
    try {
      await save.mutateAsync({ bills: bills.map((b) => b.bill), ...said })
      toast.success('Saved')
      onSaid()
    } catch (e) {
      setProblem(messageOf(e))
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !save.isPending && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{only ? `What ${only.number} is` : `What these ${bills.length} sales are`}</DialogTitle>
          <DialogDescription>For the GST returns only. The books do not change.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3">
          <Field label="Kind of supply">
            {(p) => (
              <Select {...p} value={now.supply_type} onChange={(e) => put({ supply_type: e.target.value })}>
                <option value="">Ordinary sale</option>
                {choices.supply_types.filter((t) => t.code).map((t) => (
                  <option key={t.code} value={t.code}>{t.name}</option>
                ))}
              </Select>
            )}
          </Field>
          {now.supply_type === 'REVERSE_CHARGE' && (
            <Field label="GST rate the buyer pays, %">{(p) => <Input {...p} inputMode="decimal" className="w-28" value={now.buyer_rate} onChange={(e) => put({ buyer_rate: e.target.value || null })} />}</Field>
          )}
          {now.supply_type.startsWith('EXPORT') && (
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Shipping bill no." hint="Can come later.">{(p) => <Input {...p} value={now.shipping_bill_no} onChange={(e) => put({ shipping_bill_no: e.target.value.trim() })} />}</Field>
              <Field label="Shipping bill date">{(p) => <Input {...p} type="date" value={now.shipping_bill_date} onChange={(e) => put({ shipping_bill_date: e.target.value || null })} />}</Field>
              <Field label="Port code">{(p) => <Input {...p} maxLength={6} value={now.port_code} onChange={(e) => put({ port_code: e.target.value.trim().toUpperCase() })} />}</Field>
            </div>
          )}
          <Field label="Sold through an e-commerce operator">
            {(p) => (
              <Select {...p} value={now.ecommerce} onChange={(e) => put({ ecommerce: e.target.value, ...(e.target.value ? {} : { ecommerce_gstin: '' }) })}>
                <option value="">No</option>
                {choices.ecommerce_roles.filter((t) => t.code).map((t) => (
                  <option key={t.code} value={t.code}>{t.name}</option>
                ))}
              </Select>
            )}
          </Field>
          {now.ecommerce && (
            <Field label={now.ecommerce === 'AS_OPERATOR' ? 'The supplier’s GSTIN, if it has one' : 'The operator’s GSTIN'}>
              {(p) => <Input {...p} maxLength={15} value={now.ecommerce_gstin} onChange={(e) => put({ ecommerce_gstin: e.target.value.trim().toUpperCase() })} />}
            </Field>
          )}
          <Checkbox label="This is a debit note to the customer" checked={now.is_debit_note} onChange={(e) => put({ is_debit_note: e.target.checked })} />
          {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
        </div>
        <DialogFooter>
          <Button variant="secondary" disabled={save.isPending} onClick={onClose}>Close</Button>
          <Button loading={save.isPending} disabled={Object.keys(said).length === 0} onClick={() => void submit()}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
