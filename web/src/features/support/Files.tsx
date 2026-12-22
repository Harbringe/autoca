// Pictures, recordings and documents in a conversation: choosing them, and showing the ones that were sent.

import { FileText, Paperclip, Play, Video, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ClipboardEvent, type DragEvent } from 'react'
import { fileUrl, type SentFile } from '@/api/queries/support'
import { Button } from '@/components/ui/button'
import { addFiles, canRecord, editDraft, sizeOf, startRecording, useDraft, useDrafts, type DraftKey } from './drafts'

const ACCEPT = 'image/png,image/jpeg,image/webp,image/gif,video/mp4,video/webm,video/quicktime,.pdf,.xlsx,.xls,.docx,.doc,.csv,.txt,.xml,.json'

/** Paste a screenshot or drop files anywhere on the form this is spread onto. */
export const takesFiles = (key: DraftKey) => ({
  onPaste: (e: ClipboardEvent) => {
    const files = [...e.clipboardData.files]
    if (!files.length) return
    e.preventDefault()
    addFiles(key, files)
  },
  onDragOver: (e: DragEvent) => e.preventDefault(),
  onDrop: (e: DragEvent) => {
    e.preventDefault()
    addFiles(key, [...e.dataTransfer.files])
  },
})

export function FilePicker({ at, onRecord, back }: { at: DraftKey; onRecord?: () => void; back: () => void }) {
  const { files, problem } = useDraft(at)
  const { recording } = useDrafts()
  const input = useRef<HTMLInputElement>(null)
  return (
    <div className="grid gap-2">
      {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
      {files.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label="Files to send">
          {files.map((f, i) => <Chosen key={`${i}${f.name}${f.size}`} file={f} remove={() => editDraft(at, { files: files.filter((_, n) => n !== i) })} />)}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <input ref={input} type="file" multiple hidden accept={ACCEPT} aria-label="Files" onChange={(e) => { addFiles(at, [...(e.target.files ?? [])]); e.target.value = '' }} />
        <Button type="button" variant="outline" size="sm" onClick={() => input.current?.click()}><Paperclip aria-hidden />Attach</Button>
        {canRecord() && <Button type="button" variant="outline" size="sm" disabled={!!recording} onClick={() => void startRecording(at, back).then((on) => on && onRecord?.())}><Video aria-hidden />Record screen</Button>}
        <span className="text-xs text-muted-foreground max-sm:hidden">or paste a screenshot (Ctrl V)</span>
      </div>
      {files.length > 0 && <p className="text-xs text-muted-foreground">Support will see everything in these. Cover account numbers and names they do not need.</p>}
    </div>
  )
}

function Chosen({ file, remove }: { file: File; remove: () => void }) {
  const shows = file.type.startsWith('image/') || file.type.startsWith('video/')
  const url = useMemo(() => (shows ? URL.createObjectURL(file) : ''), [file, shows])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return (
    <li className="relative grid w-40 gap-1 rounded-md border bg-card p-2 text-xs">
      {file.type.startsWith('image/') && <img src={url} alt="" className="h-20 w-full rounded object-contain" />}
      {file.type.startsWith('video/') && <video src={url} controls muted className="h-20 w-full rounded bg-black" aria-label="Your recording" />}
      {!shows && <FileText className="m-auto h-20 w-8 text-muted-foreground" strokeWidth={1.25} aria-hidden />}
      <span className="truncate font-medium" title={file.name}>{file.name}</span>
      <span className="text-muted-foreground">{sizeOf(file.size)}</span>
      <button type="button" aria-label={`Remove ${file.name}`} onClick={remove} className="absolute right-1 top-1 grid size-6 place-items-center rounded-full border bg-card hover:bg-hover"><X className="size-3.5" aria-hidden /></button>
    </li>
  )
}

export function SentFiles({ number, files }: { number: number; files: SentFile[] }) {
  if (!files.length) return null
  return (
    <ul className="mt-2 flex flex-wrap gap-2">
      {files.map((f) => (
        <li key={f.id} className="max-w-full">
          {f.kind === 'image' ? (
            <a href={fileUrl(number, f.id)} target="_blank" rel="noreferrer" title={`Open ${f.name}`}><img src={fileUrl(number, f.id)} alt={f.name} loading="lazy" className="h-40 max-w-full rounded-md border object-contain" /></a>
          ) : f.kind === 'video' ? (
            <Recording name={f.name} size={f.size} src={fileUrl(number, f.id)} />
          ) : (
            <a href={fileUrl(number, f.id)} download={f.name} className="flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm font-medium text-link hover:underline"><FileText className="size-4 shrink-0" aria-hidden /><span className="[overflow-wrap:anywhere]">{f.name}</span><span className="text-xs text-muted-foreground">{sizeOf(f.size)}</span></a>
          )}
        </li>
      ))}
    </ul>
  )
}

/** Loaded when asked for. A browser's own recording does not say how long it is until its end has been read, so that is read first. */
function Recording({ name, size, src }: { name: string; size: number; src: string }) {
  const [open, setOpen] = useState(false)
  if (!open) return <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}><Play aria-hidden />Play {name} ({sizeOf(size)})</Button>
  return (
    <video
      src={src}
      controls
      muted
      aria-label={name}
      className="max-h-96 w-full rounded-md bg-black"
      onLoadedMetadata={(e) => {
        const video = e.currentTarget
        const play = () => void video.play()?.catch(() => {})
        if (Number.isFinite(video.duration)) return play()
        video.addEventListener('seeked', () => { video.addEventListener('seeked', play, { once: true }); video.currentTime = 0 }, { once: true })
        video.currentTime = 1e7
      }}
    />
  )
}
