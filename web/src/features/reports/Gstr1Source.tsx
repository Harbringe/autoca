// Which return is sent for the period: the books' own, or a GSTR-1 file exported from Tally. The file is compared with the books.

import { AlertTriangle, CheckCircle2, FileUp } from 'lucide-react'
import { useRef } from 'react'
import { messageOf } from '@/api/errors'
import { useGstr1Source, type Gstr1FilingState } from '@/api/queries/books'
import { Button } from '@/components/ui/button'
import { formatDateTime } from '@/lib/format'
import { toast } from '@/lib/toast'
import { useSession } from '@/session/session'

const SHOWN = 20

export function Gstr1Source({
  clientId,
  registration,
  month,
  state,
  onChanged,
}: {
  clientId: string
  registration: string
  month: string
  state: Gstr1FilingState
  onChanged: () => void
}) {
  const { can } = useSession()
  const input = useRef<HTMLInputElement>(null)
  const source = useGstr1Source(clientId, registration, month)
  const file = state.file
  const changeable = can('gst.prepare') && state.status !== 'FILED'
  if (!file && !changeable) return null

  function set(chosen: File | null, done: string) {
    source.mutate(chosen, {
      onSuccess: () => {
        onChanged()
        toast.success(done)
      },
      onError: (e) => toast.error(messageOf(e)),
    })
  }

  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span>
          Return from: <b className="font-medium">{file ? `Tally file ${file.filename}` : "AutoCA's books"}</b>
        </span>
        {file && (
          <span className="text-muted-foreground">
            {file.sales} entries · added {formatDateTime(file.added_at)}
          </span>
        )}
        {changeable && (
          <>
            <input
              ref={input}
              type="file"
              accept=".json,application/json"
              className="sr-only"
              tabIndex={-1}
              aria-label="GSTR-1 JSON from Tally"
              onChange={(e) => {
                const chosen = e.target.files?.[0]
                e.target.value = ''
                if (chosen) set(chosen, 'This period will be sent from the Tally file')
              }}
            />
            <Button size="sm" variant="outline" disabled={source.isPending} onClick={() => input.current?.click()}>
              <FileUp /> {file ? 'Replace the file' : 'Use a Tally GSTR-1 file'}
            </Button>
            {file && (
              <Button size="sm" variant="ghost" disabled={source.isPending} onClick={() => set(null, "This period will be sent from AutoCA's books")}>
                Use the books instead
              </Button>
            )}
          </>
        )}
      </div>
      {file && (
        <>
          <p className="text-muted-foreground">The tables below are the books'. What is sent is the file.</p>
          {file.extra_tables.length > 0 && <p className="text-muted-foreground">Also in the file: {file.extra_tables.join(', ')}.</p>}
          {file.books_empty && <p>The books have no sales for this period, so there is nothing to compare the file with.</p>}
          {!file.books_empty && file.differences.length === 0 && (
            <p className="flex items-center gap-2">
              <CheckCircle2 className="size-4 shrink-0" aria-hidden /> The file and the books agree.
            </p>
          )}
          {file.differences.length > 0 && (
            <div className="grid gap-1">
              <p>The file and the books disagree on {file.differences.length}. The file is what will be sent.</p>
              <ul className="grid gap-1" aria-label="Where the file and the books disagree">
                {file.differences.slice(0, SHOWN).map((line) => (
                  <li key={line} className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden /> {line}
                  </li>
                ))}
              </ul>
              {file.differences.length > SHOWN && <p className="text-muted-foreground">and {file.differences.length - SHOWN} more.</p>}
            </div>
          )}
        </>
      )}
    </div>
  )
}
