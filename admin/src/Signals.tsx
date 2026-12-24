import { useEffect, useState, useSyncExternalStore } from 'react'
import { isWorking, onTold, onWorking, type Told } from './feedback'

/** The line along the top while something is being fetched or sent, and the word at the bottom on how a change ended. */
export function Signals() {
  const busy = useSyncExternalStore(onWorking, isWorking)
  const [told, setTold] = useState<(Told & { id: number }) | null>(null)
  useEffect(() => onTold((t) => setTold((was) => ({ ...t, id: (was?.id ?? 0) + 1 }))), [])
  useEffect(() => {
    if (!told) return
    const timer = setTimeout(() => setTold(null), told.bad ? 8000 : 2500)
    return () => clearTimeout(timer)
  }, [told])
  return (
    <>
      <div className={busy ? 'working on' : 'working'} aria-hidden="true"><i /></div>
      <div className="toasts" role="status">
        {told && (
          // The page says what went wrong too, and reads it out; this is for when that is scrolled out of sight.
          <p key={told.id} className={told.bad ? 'toast bad' : 'toast'} aria-hidden={told.bad || undefined}>
            {told.message}
          </p>
        )}
      </div>
    </>
  )
}
