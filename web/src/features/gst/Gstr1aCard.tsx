// What this period's GSTR-1A would carry, from what was decided above. It is open between the GSTR-1 and the GSTR-3B. No provider sends one, so
// it is entered on the GST portal; fetching the period again reads it back.

import { useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { gstr1a } from '@/api/queries/gstSales'
import { Button } from '@/components/ui/button'
import { saveFile } from '@/platform/download'

export function Gstr1aCard({ clientId, registration, month }: { clientId: string; registration: string; month: string }) {
  const s = useQuery(gstr1a(clientId, registration, month)).data
  if (!s?.possible) return null
  const save = () => void saveFile(`gstr1a-${month}.json`, new Blob([JSON.stringify(s.payload, null, 2)], { type: 'application/json' }))
  return (
    <section className="grid gap-2 text-sm" aria-label="GSTR-1A">
      <h3 className="text-[15px] font-semibold text-heading">GSTR-1A: put it right before the GSTR-3B</h3>
      <p className="text-muted-foreground">
        Until this period’s GSTR-3B is filed, its sales can be corrected in a GSTR-1A, filed on the GST portal. Otherwise they go in a later GSTR-1.
      </p>
      {s.on_portal.length > 0 && <p>The GSTR-1A on the portal has {s.on_portal.map((t) => `${t.rows} in ${t.table}`).join(', ')}.</p>}
      {s.items.length === 0 ? (
        <p>{s.on_portal.length > 0 ? 'Nothing more is waiting for it.' : 'Nothing is waiting for it. What you choose above to amend, or to report in a later GSTR-1, is listed here while a GSTR-1A can still carry it.'}</p>
      ) : (
        <>
          <ul className="list-disc pl-5" aria-label="To enter in the GSTR-1A">
            {s.items.map((i) => (
              <li key={i.what}>{i.what}: {i.how}</li>
            ))}
          </ul>
          <div>
            <Button size="sm" variant="secondary" onClick={save}><Download /> Download the figures</Button>
          </div>
          <p className="text-muted-foreground">
            Enter these in GSTR-1A on the portal and file it, then use “Fetch again” here. The file has the portal’s own table names; whether the portal takes it as an upload for a GSTR-1A has not been tried.
          </p>
        </>
      )}
      {s.problems.map((p) => (
        <p key={p}>{p}</p>
      ))}
    </section>
  )
}
