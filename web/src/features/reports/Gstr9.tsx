// The annual return of one GSTIN for the financial year on screen.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { gstRegistrations } from '@/api/queries/gst'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { NineC } from './NineC'
import { PortalReturn } from './PortalReturn'

export function Gstr9({ clientId, fy }: { clientId: string; fy: number }) {
  const registrations = useQuery(gstRegistrations(clientId))
  const [chosen, setChosen] = useState('')
  const [open, setOpen] = useState(false)
  const [reconciling, setReconciling] = useState(false)
  const list = registrations.data ?? []
  const reg = list.find((r) => r.id === chosen) ?? list[0]
  if (!reg) return null
  const year = `${fy}-${String((fy + 1) % 100).padStart(2, '0')}`
  return (
    <section aria-label="GSTR-9" className="grid gap-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium">GSTR-9, the annual return for {year}</h3>
        {list.length > 1 && (
          <Select aria-label="GSTR-9 GSTIN" className="h-9 w-auto" value={reg.id} onChange={(e) => setChosen(e.target.value)}>
            {list.map((r) => (
              <option key={r.id} value={r.id}>{r.gstin}</option>
            ))}
          </Select>
        )}
        {!open && <Button size="sm" variant="outline" onClick={() => setOpen(true)}>Open the GSTR-9</Button>}
        {!reconciling && <Button size="sm" variant="outline" onClick={() => setReconciling(true)}>Open the GSTR-9C</Button>}
      </div>
      {open && <PortalReturn key={`${reg.id}/${year}`} clientId={clientId} registration={{ id: reg.id, gstin: reg.gstin }} form="gstr9" period={year} />}
      {reconciling && <NineC key={`c/${reg.id}/${year}`} clientId={clientId} registration={reg.id} period={year} />}
    </section>
  )
}
