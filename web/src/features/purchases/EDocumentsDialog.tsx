// The e-invoice and e-way bill JSON for a sales invoice, drafted from the books. What the books do not hold (addresses, pincodes, the
// distance and vehicle) is asked for here and the draft is refreshed. Each file can be downloaded to be uploaded on NIC's site; where the
// server is switched on for it, the documents are also made, changed and cancelled from here (EDocumentActions).

import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { raw } from '@/api/client'
import { messageOf } from '@/api/errors'
import { V1 } from '@/api/queries/clients'
import { billEDocument } from '@/api/queries/gstReturns'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { saveFile } from '@/platform/download'
import { toast } from '@/lib/toast'
import { EDocumentActions } from './EDocumentActions'

interface Doc {
  json: unknown
  missing: string[]
  required?: boolean
}
interface Drafts {
  eligible: boolean
  note: string
  e_invoice: Doc | null
  eway_bill: Doc | null
}

const FIELDS: { key: string; label: string; width?: string }[] = [
  { key: 'seller_address', label: 'Your address', width: 'w-64' },
  { key: 'seller_place', label: 'Your place', width: 'w-36' },
  { key: 'seller_pin', label: 'Your pincode', width: 'w-28' },
  { key: 'buyer_address', label: 'Buyer address', width: 'w-64' },
  { key: 'buyer_place', label: 'Buyer place', width: 'w-36' },
  { key: 'buyer_pin', label: 'Buyer pincode', width: 'w-28' },
  { key: 'distance_km', label: 'Distance (km)', width: 'w-28' },
  { key: 'vehicle_no', label: 'Vehicle number', width: 'w-36' },
  { key: 'transporter_id', label: 'Transporter id', width: 'w-40' },
  { key: 'transporter_name', label: 'Transporter name', width: 'w-48' },
  { key: 'transport_doc_no', label: 'Transport document no.', width: 'w-40' },
  { key: 'transport_doc_date', label: 'Transport document date', width: 'w-40' },
  { key: 'country', label: 'Country, for an export (two letters)', width: 'w-28' },
]
const MODES = [['ROAD', 'Road'], ['RAIL', 'Rail'], ['AIR', 'Air'], ['SHIP', 'Ship']] as const

function bodyOf(values: Record<string, string>) {
  const body: Record<string, string | number> = {}
  for (const [k, v] of Object.entries(values)) if (v.trim()) body[k] = k === 'distance_km' ? Number(v) : v.trim()
  return body
}

export function EDocumentsDialog({ clientId, billId, reference, onClose }: { clientId: string; billId: string; reference: string; onClose: () => void }) {
  const [values, setValues] = useState<Record<string, string>>({})
  const [drafts, setDrafts] = useState<Drafts | null>(null)
  const make = useMutation({
    mutationFn: (details: Record<string, string | number>) => raw.post<Drafts>(`${V1}/clients/${clientId}/bills/${billId}/e-documents/`, details),
    onSuccess: setDrafts,
    onError: (e) => toast.error(messageOf(e)),
  })
  const state = useQuery(billEDocument(clientId, billId))

  // What was given before for this bill, this client or this buyer fills the form once; what is typed since is kept.
  useEffect(() => {
    if (!state.isFetched) return
    const before = Object.fromEntries(Object.entries(state.data?.details ?? {}).map(([k, v]) => [k, String(v ?? '')]))
    setValues((typed) => ({ ...before, ...typed }))
    make.mutate(bodyOf(before))
  }, [state.isFetched]) // eslint-disable-line react-hooks/exhaustive-deps

  async function download(doc: Doc, name: string) {
    await saveFile(name, new Blob([JSON.stringify(doc.json, null, 2)], { type: 'application/json' }))
  }

  const section = (title: string, doc: Doc | null, file: string) =>
    doc && (
      <section aria-label={title} className="grid gap-1">
        <h3 className="font-medium">
          {title}
          {doc.required === true && <span className="ml-2 text-xs text-muted-foreground">needed: the invoice is over ₹50,000</span>}
        </h3>
        {doc.missing.length > 0 ? (
          <ul className="list-disc pl-5 text-xs">
            {doc.missing.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground">Nothing missing.</p>
        )}
        <div>
          <Button size="sm" variant="outline" onClick={() => void download(doc, file)}>
            Download {title} JSON
          </Button>
        </div>
      </section>
    )

  const going = state.data?.going
  const supplier = going === 'to_supplier'
  const fields = supplier ? FIELDS.filter((f) => f.key !== 'country').map((f) => ({ ...f, label: f.label.replace('Buyer', 'Supplier') })) : FIELDS
  const what = supplier ? 'E-way bill' : 'E-invoice and e-way bill'

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{what} for {reference}</DialogTitle>
          <DialogDescription>
            Drafted from the books. Add what is missing, then {state.data?.enabled ? 'make the documents here, or ' : ''}download the files to upload on the government site.
          </DialogDescription>
        </DialogHeader>
        {drafts && !drafts.eligible && <p className="text-sm">{drafts.note}</p>}
        {drafts?.eligible && (
          <div className="grid gap-3 text-sm">
            <p className="text-xs text-muted-foreground">{drafts.note}</p>
            {going === 'from_customer' && <p>The goods come back: the e-way bill is from the buyer’s address to yours.</p>}
            {supplier && <p>The goods go back: the e-way bill is from your address to the supplier’s.</p>}
            <div className="flex flex-wrap gap-2">
              {fields.map((f) => (
                <label key={f.key} className="grid gap-0.5 text-xs text-muted-foreground">
                  <span aria-hidden>{f.label}</span>
                  <Input aria-label={f.label} className={f.width} type={f.key === 'transport_doc_date' ? 'date' : undefined} value={values[f.key] ?? ''} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
                </label>
              ))}
              <label className="grid gap-0.5 text-xs text-muted-foreground">
                <span aria-hidden>Goods go by</span>
                <select aria-label="Goods go by" className="h-9 rounded-md border border-border-strong bg-transparent px-2" value={values.mode ?? 'ROAD'} onChange={(e) => setValues({ ...values, mode: e.target.value })}>
                  {MODES.map(([code, name]) => (
                    <option key={code} value={code}>{name}</option>
                  ))}
                </select>
              </label>
            </div>
            <div>
              <Button size="sm" loading={make.isPending} onClick={() => make.mutate(bodyOf(values))}>
                Update the draft
              </Button>
            </div>
            {state.data?.enabled && (state.data.can_issue || state.data.can_travel) && (
              <EDocumentActions
                clientId={clientId} billId={billId} state={state.data} details={bodyOf(values)}
                missing={drafts.e_invoice?.missing ?? []}
              />
            )}
            {!(state.data?.irn && !state.data.irn_cancelled_at) && section('E-invoice', drafts.e_invoice, `e-invoice-${reference}.json`)}
            {!(state.data?.ewb_no && !state.data.ewb_cancelled_at) && section('E-way bill', drafts.eway_bill, `eway-bill-${reference}.json`)}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
