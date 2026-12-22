// Which GSTIN a return working is for. Shown only when the client has several, with what names none of them.

import type { ByGstin } from '@/api/queries/books'

export function GstinPicker({ label, data, onChange }: { label: string; data: ByGstin; onChange: (registration: string) => void }) {
  // A server older than the per-GSTIN working sends neither field.
  if ((data.registrations?.length ?? 0) < 2) return null
  return (
    <>
      <select
        aria-label={`${label} GSTIN`}
        className="h-9 rounded-md border border-border-strong bg-transparent px-2"
        value={data.registration?.id ?? ''}
        onChange={(e) => onChange(e.target.value)}
      >
        {data.registrations.map((r) => (
          <option key={r.id} value={r.id}>
            {r.gstin}
          </option>
        ))}
      </select>
      {data.unassigned > 0 && <span className="text-muted-foreground">{data.unassigned} name no GSTIN of the client's, so are in neither return.</span>}
    </>
  )
}
