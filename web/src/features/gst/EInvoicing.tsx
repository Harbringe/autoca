// E-invoices for each GSTIN: whether they apply, looking one up by its number (IRN), and the API logins NIC gives the taxpayer.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api/errors'
import { nicLogins, useNicActions, type NicService } from '@/api/queries/gstReturns'
import type { GstRegistration } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { formatPaise } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'
import { TripSheets } from './TripSheets'

const SERVICES: [NicService, string][] = [['EINVOICE', 'E-invoice'], ['EWAYBILL', 'E-way bill']]

export function EInvoicing({ clientId, registrations }: { clientId: string; registrations: GstRegistration[] }) {
  return (
    <section aria-labelledby="e-invoicing" className="grid gap-3">
      <h2 id="e-invoicing" className="text-[15px] font-semibold text-heading">E-invoices and e-way bills</h2>
      {registrations.map((r) => (
        <OneGstin key={r.id} clientId={clientId} registration={r} />
      ))}
    </section>
  )
}

function OneGstin({ clientId, registration }: { clientId: string; registration: GstRegistration }) {
  const { can } = useSession()
  const logins = useQuery(nicLogins(clientId, registration.id))
  const { save, remove, applies, lookUp } = useNicActions(clientId, registration.id)
  const [adding, setAdding] = useState<NicService | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [irn, setIrn] = useState('')
  const prepare = can('gst.prepare')
  const fail = (e: unknown) => void toast.error(messageOf(e))
  const found = lookUp.data

  function close() {
    setAdding(null)
    setUsername('')
    setPassword('')
  }

  return (
    <div className="grid gap-2 rounded-lg border bg-card p-3 text-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="num font-semibold text-heading">{registration.gstin}</span>
        {prepare && (
          <Button size="sm" variant="secondary" loading={applies.isPending} onClick={() => applies.mutate(undefined, { onError: fail })}>Do e-invoices apply?</Button>
        )}
        {applies.data && (
          <span role="status">
            {applies.data.applies
              ? `Yes: turnover was over ₹5 crore in ${applies.data.years_over.join(', ')}.`
              : applies.data.unknown.length > 0
                ? `Not by the years the portal has. It has no turnover for ${applies.data.unknown.join(', ')}.`
                : 'No: turnover has not been over ₹5 crore in any year since 2017-18.'}
          </span>
        )}
      </div>
      {logins.data?.enabled ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {SERVICES.map(([service, name]) => (
            <span key={service} className="flex items-center gap-2">
              {name} login
              {logins.data.logins[service] ? <Badge tone="success">Saved</Badge> : <span className="text-muted-foreground">not added</span>}
              {prepare && <Button size="sm" variant="ghost" onClick={() => setAdding(service)}>{logins.data.logins[service] ? 'Replace' : 'Add'}</Button>}
              {prepare && logins.data.logins[service] && (
                <Button size="sm" variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(service, { onError: fail })}>Forget</Button>
              )}
            </span>
          ))}
        </div>
      ) : (
        logins.data && <p className="text-muted-foreground">Making e-invoices and e-way bills from here is not switched on for this server. Their files can still be downloaded from each sale.</p>
      )}
      {adding && (
        <form
          className="grid gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate({ service: adding, username, password }, { onSuccess: () => { close(); toast.success('Login accepted and saved') }, onError: fail })
          }}
        >
          <p className="text-muted-foreground">
            The API user the taxpayer made on the {adding === 'EINVOICE' ? 'e-invoice' : 'e-way bill'} site for Sandbox (Quicko) as the GST provider. It is tried once, kept encrypted and never shown again.
          </p>
          <div className="flex flex-wrap items-end gap-2">
            <Input aria-label="API username" placeholder="API username" autoComplete="off" className="w-56" value={username} onChange={(e) => setUsername(e.target.value)} />
            <Input aria-label="API password" placeholder="API password" type="password" autoComplete="new-password" className="w-56" value={password} onChange={(e) => setPassword(e.target.value)} />
            <Button size="sm" type="submit" loading={save.isPending} disabled={!username || !password}>Try it and save</Button>
            <Button size="sm" type="button" variant="ghost" onClick={close}>Close</Button>
          </div>
        </form>
      )}
      {logins.data?.enabled && logins.data.logins.EWAYBILL && <TripSheets clientId={clientId} registration={registration.id} />}
      {prepare && (
        <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); lookUp.mutate(irn.trim(), { onError: fail }) }}>
          <Input aria-label={`IRN to look up for ${registration.gstin}`} placeholder="Look up an e-invoice: its 64-character IRN" className="w-96 max-w-full" value={irn} onChange={(e) => setIrn(e.target.value)} />
          <Button size="sm" variant="secondary" type="submit" loading={lookUp.isPending} disabled={!/^[0-9a-fA-F]{64}$/.test(irn.trim())}>Look up</Button>
        </form>
      )}
      {found && (
        <p role="status">
          {found.sold ? 'Sale' : 'Purchase'} {found.number} of {found.date}, {found.party} ({found.gstin}), {formatPaise(found.total_paise)}
          {found.status === 'cancelled' ? ', cancelled' : ''}. {!found.bill ? 'It is not in the books.' : found.agrees ? 'The books have it at the same value.' : 'The books have it at another value.'}
        </p>
      )}
    </div>
  )
}
