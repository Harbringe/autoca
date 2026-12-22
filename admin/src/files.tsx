// Files in a ticket: choosing them for a reply, and showing what was sent.
import { useEffect, useMemo, useRef, useState } from 'react'

export interface SentFile {
  id: string
  name: string
  size: number
  kind: 'image' | 'video' | 'file'
}
const MB = 1024 * 1024
export const sizeOf = (bytes: number) => (bytes < MB ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / MB).toFixed(1)} MB`)

export function Picked({ files, change }: { files: File[]; change: (files: File[]) => void }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      {files.length > 0 && (
        <ul className="files" aria-label="Files to send">
          {files.map((f, i) => (
            <li key={`${i}${f.name}${f.size}`} className="file">
              <Thumb file={f} />
              <span>{f.name} <span className="muted">{sizeOf(f.size)}</span></span>
              <button type="button" className="quiet" aria-label={`Remove ${f.name}`} onClick={() => change(files.filter((_, n) => n !== i))}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      <div className="row">
        <input ref={input} type="file" multiple hidden aria-label="Files" onChange={(e) => { change([...files, ...(e.target.files ?? [])].slice(0, 5)); e.target.value = '' }} />
        <button type="button" onClick={() => input.current?.click()}>Attach files</button>
        <span className="muted small">or paste a screenshot (Ctrl V). Enter sends, Shift Enter starts a new line.</span>
      </div>
    </>
  )
}

function Thumb({ file }: { file: File }) {
  const url = useMemo(() => (file.type.startsWith('image/') ? URL.createObjectURL(file) : ''), [file])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return url ? <img src={url} alt="" /> : null
}

export function SentFiles({ number, files }: { number: number; files: SentFile[] }) {
  if (!files.length) return null
  return (
    <ul className="files">
      {files.map((f) => {
        const url = `/admin-api/support/tickets/${number}/files/${f.id}`
        return (
          <li key={f.id}>
            {f.kind === 'image' ? (
              <a href={url} target="_blank" rel="noreferrer" title={`Open ${f.name}`}><img src={url} alt={f.name} loading="lazy" className="shot" /></a>
            ) : f.kind === 'video' ? (
              <Recording name={f.name} size={f.size} src={url} />
            ) : (
              <a className="link" href={url} download={f.name}>{f.name} ({sizeOf(f.size)})</a>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** Loaded when asked for. A browser's own recording does not say how long it is until its end has been read, so that is read first. */
function Recording({ name, size, src }: { name: string; size: number; src: string }) {
  const [open, setOpen] = useState(false)
  if (!open) return <button type="button" onClick={() => setOpen(true)}>Play {name} ({sizeOf(size)})</button>
  return (
    <video
      src={src}
      controls
      muted
      aria-label={name}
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
