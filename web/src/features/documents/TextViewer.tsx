// A stored file that is words rather than pages: JSON indented, CSV as a table, XML one element per line, anything else as
// it was written. The text is always shown as text (React escapes it), so an HTML or XML file can never run as a page.

import { useQuery } from '@tanstack/react-query'
import { Download, WrapText } from 'lucide-react'
import { useMemo, useState } from 'react'
import { raw } from '@/api/client'
import { V1 } from '@/api/queries/clients'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { indentJson, parseDelimited, sizeWords, tidyXml } from './textView'

interface StoredText {
  filename: string
  kind: 'json' | 'csv' | 'xml' | 'text'
  text: string
  truncated: boolean
  size: number
}

const KIND_LABEL: Record<StoredText['kind'], string> = { json: 'JSON', csv: 'CSV', xml: 'XML', text: 'Text' }

function Unreadable({ documentId }: { documentId: string }) {
  return (
    <div className="grid h-full min-h-[16rem] place-items-center rounded-md border bg-muted/30 p-6 text-center text-sm text-muted-foreground">
      <div className="grid gap-2">
        <p>This file cannot be shown here.</p>
        <Button asChild size="sm" variant="outline">
          <a href={`${V1}/documents/${documentId}/download/`}>
            <Download /> Download the original
          </a>
        </Button>
      </div>
    </div>
  )
}

export function TextViewer({ documentId, className, loading }: { documentId: string; className?: string; loading: React.ReactNode }) {
  const stored = useQuery({
    queryKey: ['documents', documentId, 'text'],
    queryFn: () => raw.get<StoredText>(`${V1}/documents/${documentId}/text/`),
    retry: false,
    staleTime: 300_000,
  })
  const [wrap, setWrap] = useState(false)
  const [asTable, setAsTable] = useState(true)
  const data = stored.data
  const shown = useMemo(() => {
    if (!data) return ''
    if (data.kind === 'json') return indentJson(data.text)
    if (data.kind === 'xml') return tidyXml(data.text)
    return data.text
  }, [data])
  const table = useMemo(() => (data?.kind === 'csv' ? parseDelimited(data.text) : null), [data])

  if (stored.isPending) return <>{loading}</>
  if (stored.isError || !data) return <Unreadable documentId={documentId} />

  const showTable = !!table && asTable && table.rows.length > 0
  const lines = showTable ? 0 : shown.split('\n').length
  return (
    <div className={cn('grid h-full min-h-0 grid-rows-[auto_1fr] gap-2', className)}>
      <div className="no-print flex flex-wrap items-center justify-between gap-2 text-sm">
        <p className="text-muted-foreground">
          <span className="font-medium text-heading">{KIND_LABEL[data.kind]}</span> · {sizeWords(data.size)}
          {showTable ? ` · ${table!.rows.length.toLocaleString('en-IN')}${table!.more ? '+' : ''} rows` : ` · ${lines.toLocaleString('en-IN')} lines`}
          {(data.truncated || (showTable && table!.more)) && ' · only the start is shown; download for the whole file'}
        </p>
        <div className="flex items-center gap-1">
          {table && (
            <Button size="sm" variant="ghost" aria-pressed={!asTable} onClick={() => setAsTable((t) => !t)}>
              {asTable ? 'Show raw text' : 'Show as table'}
            </Button>
          )}
          {!showTable && (
            <Button size="sm" variant="ghost" aria-pressed={wrap} onClick={() => setWrap((w) => !w)}>
              <WrapText /> {wrap ? 'No wrap' : 'Wrap lines'}
            </Button>
          )}
          <Button asChild size="icon" variant="ghost" aria-label="Download the original">
            <a href={`${V1}/documents/${documentId}/download/`}>
              <Download />
            </a>
          </Button>
        </div>
      </div>
      <div className="min-h-0 overflow-auto rounded-md border bg-card">
        {showTable ? (
          <table className="w-max min-w-full border-collapse text-[13px]">
            <caption className="sr-only">{data.filename}, the first rows</caption>
            <thead className="sticky top-0 bg-muted">
              <tr>
                <th scope="col" className="num border-b px-2 py-1 text-right font-normal text-faint">
                  #
                </th>
                {table!.rows[0]!.map((h, i) => (
                  <th key={i} scope="col" className="border-b px-2 py-1 text-left font-semibold text-heading">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table!.rows.slice(1).map((row, r) => (
                <tr key={r} className="border-b last:border-0 hover:bg-hover">
                  <td className="num px-2 py-1 text-right text-faint">{r + 1}</td>
                  {row.map((cell, c) => (
                    <td key={c} className="max-w-[40ch] truncate px-2 py-1" title={cell}>
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <pre className={cn('p-3 font-mono text-[12.5px] leading-relaxed', wrap ? 'whitespace-pre-wrap break-words' : 'whitespace-pre')}>{shown}</pre>
        )}
      </div>
    </div>
  )
}
