// A stored file shown as pages beside a form: next and previous, zoom, and the original one click away. A PDF, a photo, or
// a spreadsheet or Word file converted to pages by the server, all look the same here. The page images are plain
// same-origin images, so nothing about the page's security policy has to loosen to show them.

import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, Download, RotateCw, ZoomIn, ZoomOut } from 'lucide-react'
import { useState } from 'react'
import { raw } from '@/api/client'
import { V1 } from '@/api/queries/clients'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { isTextFile } from './textView'
import { TextViewer } from './TextViewer'

interface Preview {
  pages: number
  filename: string
}

const ZOOMS = [0.75, 1, 1.5, 2]

/** What the viewer looks like while a file is still being read: a blank page that breathes. */
export function ViewerSkeleton({ label }: { label?: string }) {
  return (
    <div className="grid h-full min-h-[28rem] place-items-center rounded-md border bg-muted/30 p-6" aria-busy="true">
      <div className="grid w-full max-w-sm gap-3">
        <div className="skeleton h-5 w-2/3 rounded" aria-hidden />
        <div className="skeleton h-3 w-full rounded" aria-hidden />
        <div className="skeleton h-3 w-5/6 rounded" aria-hidden />
        <div className="skeleton mt-3 h-24 w-full rounded" aria-hidden />
        <div className="skeleton h-3 w-4/6 rounded" aria-hidden />
        <div className="skeleton h-3 w-3/6 rounded" aria-hidden />
        <p className="mt-2 text-center text-sm text-muted-foreground">{label ?? 'Reading the file…'}</p>
      </div>
    </div>
  )
}

/**
 * A stored file in the viewer. Text files (JSON, CSV, XML and the like) are shown as text; everything else as pages, and a
 * file that cannot be drawn as pages is tried as text before giving up, so anything readable is readable here.
 */
export function DocumentViewer({ documentId, filename, className }: { documentId: string; filename?: string; className?: string }) {
  if (isTextFile(filename)) return <TextViewer documentId={documentId} className={className} loading={<ViewerSkeleton label="Reading the file…" />} />
  return <PageViewer documentId={documentId} className={className} />
}

function PageViewer({ documentId, className }: { documentId: string; className?: string }) {
  const info = useQuery({
    queryKey: ['documents', documentId, 'preview'],
    queryFn: () => raw.get<Preview>(`${V1}/documents/${documentId}/preview/`),
    retry: false,
    staleTime: 300_000,
  })
  const [page, setPage] = useState(1)
  const [zoom, setZoom] = useState(1)
  const [turn, setTurn] = useState(0)
  const [size, setSize] = useState<{ w: number; h: number } | null>(null)
  const [loaded, setLoaded] = useState<number | null>(null)
  const pages = info.data?.pages ?? 0
  const sideways = turn === 90 || turn === 270
  const src = `${V1}/documents/${documentId}/preview/${page}/`
  const alt = `Page ${page} of ${pages} of the uploaded file`
  const onLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    setLoaded(page)
    setSize({ w: e.currentTarget.naturalWidth || 1, h: e.currentTarget.naturalHeight || 1 })
  }

  if (info.isPending) return <ViewerSkeleton label="Preparing the document…" />
  if (info.isError || pages < 1) {
    // Not something that draws as pages: it may still be text under another name (an export saved as .dat, say).
    return <TextViewer documentId={documentId} className={className} loading={<ViewerSkeleton label="Reading the file…" />} />
  }

  const go = (to: number) => {
    setPage(Math.min(Math.max(to, 1), pages))
    setLoaded(null)
  }
  return (
    <div className={cn('grid h-full min-h-0 grid-rows-[auto_1fr] gap-2', className)}>
      <div className="no-print flex flex-wrap items-center justify-between gap-2 text-sm">
        <div className="flex items-center gap-1">
          <Button size="icon" variant="ghost" aria-label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}>
            <ChevronLeft />
          </Button>
          <span className="num min-w-16 text-center" aria-live="polite">
            {page} / {pages}
          </span>
          <Button size="icon" variant="ghost" aria-label="Next page" disabled={page >= pages} onClick={() => go(page + 1)}>
            <ChevronRight />
          </Button>
        </div>
        <div className="flex items-center gap-1">
          <Button size="icon" variant="ghost" aria-label="Zoom out" disabled={zoom <= ZOOMS[0]!} onClick={() => setZoom(ZOOMS[Math.max(ZOOMS.indexOf(zoom) - 1, 0)]!)}>
            <ZoomOut />
          </Button>
          <span className="num min-w-12 text-center">{Math.round(zoom * 100)}%</span>
          <Button size="icon" variant="ghost" aria-label="Zoom in" disabled={zoom >= ZOOMS[ZOOMS.length - 1]!} onClick={() => setZoom(ZOOMS[Math.min(ZOOMS.indexOf(zoom) + 1, ZOOMS.length - 1)]!)}>
            <ZoomIn />
          </Button>
          <Button size="icon" variant="ghost" aria-label="Rotate" onClick={() => setTurn((t) => (t + 90) % 360)}>
            <RotateCw />
          </Button>
          <Button asChild size="icon" variant="ghost" aria-label="Download the original">
            <a href={`${V1}/documents/${documentId}/download/`}>
              <Download />
            </a>
          </Button>
        </div>
      </div>
      <div className="relative min-h-0 overflow-auto rounded-md border bg-muted/30">
        {loaded !== page && <div className="skeleton absolute inset-0" aria-hidden />}
        {sideways && size ? (
          // A page turned on its side: a box of the turned shape, with the picture centred in it and rotated to fit.
          <div className="relative" style={{ width: `${zoom * 100 * (size.h / size.w)}%`, aspectRatio: `${size.h} / ${size.w}` }}>
            <img
              key={page}
              src={src}
              alt={alt}
              className="absolute left-1/2 top-1/2 block max-w-none bg-white"
              style={{ width: `${100 * (size.w / size.h)}%`, transform: `translate(-50%, -50%) rotate(${turn}deg)` }}
              onLoad={onLoad}
            />
          </div>
        ) : (
          <img
            key={page}
            src={src}
            alt={alt}
            style={{ width: `${zoom * 100}%`, maxWidth: 'none', transform: turn ? `rotate(${turn}deg)` : undefined }}
            className="block bg-white"
            onLoad={onLoad}
          />
        )}
      </div>
    </div>
  )
}
