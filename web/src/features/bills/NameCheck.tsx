// A shop's name written by hand is often misread, and nothing on the bill proves it as the total proves a figure. Before such a name
// is added to the books, it is shown as written, beside the box it was read into, and somebody says it is right.

import { V1 } from '@/api/queries/clients'
import { Checkbox } from '@/components/ui/controls'

export function NameCheck({ documentId, name, checked, error, onCheck }: { documentId?: string; name: string; checked: boolean; error?: string; onCheck: (checked: boolean) => void }) {
  return (
    <div role="group" aria-label="Check the name" className="grid gap-2 @xl:col-span-full">
      <p className="text-sm text-warning">This name was read from handwriting. Compare it with the bill and correct it if it is wrong.</p>
      {documentId && (
        // The head of the page, where the name is; the rest is a scroll away.
        <div role="region" aria-label="The name on the bill" tabIndex={0} className="max-h-80 max-w-md overflow-auto rounded-md border bg-muted/30">
          <img src={`${V1}/documents/${documentId}/preview/1/`} alt="The top of the bill, where the name is written" className="block w-full bg-white" />
        </div>
      )}
      <Checkbox label={`“${name.trim() || '…'}” is the name on the bill`} checked={checked} aria-invalid={error ? true : undefined} onChange={(e) => onCheck(e.target.checked)} />
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </div>
  )
}
