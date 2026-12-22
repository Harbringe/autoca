// Keeping the desk current without anybody pressing Refresh.
//
// Requests the page makes by itself carry quiet=1 once nobody has touched it for a minute. The server does not renew the session for
// those, so a computer left open is still signed out after half an hour.
import { useEffect, useRef, useState } from 'react'
import { ApiError, get } from './api'

let pressed = Date.now()
const press = () => { pressed = Date.now() }
addEventListener('pointerdown', press)
addEventListener('keydown', press)
export const byItself = (path: string) => (Date.now() - pressed > 60_000 ? `${path}${path.includes('?') ? '&' : '?'}quiet=1` : path)

/** Runs ``turn`` again and again, each time after the wait it returns; null ends it. Runs at once when the window is looked at again. */
function useTurns(turn: () => Promise<number | null>, on = true) {
  const latest = useRef(turn)
  latest.current = turn
  const kick = useRef(() => {})
  useEffect(() => {
    if (!on) return
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    let busy = false
    async function go() {
      if (stopped || busy) return
      busy = true
      clearTimeout(timer)
      const wait = await latest.current().catch((e: unknown) => (e instanceof ApiError && [401, 403, 404].includes(e.status) ? null : 10_000))
      busy = false
      if (wait === null) stopped = true
      if (!stopped) timer = setTimeout(() => void go(), wait!)
    }
    kick.current = () => void go()
    const seen = () => void go()
    document.addEventListener('visibilitychange', seen)
    void go()
    return () => {
      stopped = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', seen)
    }
  }, [on])
  return kick
}

const CHANGED = 'desk-changed'

/** One question for the whole admin: is there anything new, and how many wait for us? The lists load again when there is. */
export function useQueue(on: boolean): number {
  const [waiting, setWaiting] = useState(0)
  const stamp = useRef<number | null>(null)
  useTurns(async () => {
    const got = await get<{ stamp: number; waiting: number }>(byItself('/admin-api/support/pulse'))
    setWaiting(got.waiting)
    if (stamp.current !== null && stamp.current !== got.stamp) dispatchEvent(new Event(CHANGED))
    stamp.current = got.stamp
    return document.hidden ? 15_000 : 3000
  }, on)
  return waiting
}
export function useChanged(again: () => void) {
  useEffect(() => {
    addEventListener(CHANGED, again)
    return () => removeEventListener(CHANGED, again)
  }, [again])
}

interface Live {
  stamp: string
  here: string | null
  typing: boolean
}
/** An open ticket: loads it again when it has changed, and says whether the firm has it open. ``writing`` is a reply, never a note. */
export function useLive(number: number, again: () => void, writing: string) {
  const [live, setLive] = useState<Omit<Live, 'stamp'>>({ here: null, typing: false })
  const [news, setNews] = useState(false)
  const at = useRef({ stamp: '', moved: Date.now(), typed: 0, wait: 0 })
  const kick = useTurns(async () => {
    const now = at.current
    const doing = document.hidden || Date.now() - pressed > 180_000 ? '' : Date.now() - now.typed < 4000 ? 'typing' : 'here'
    const got = await get<Live>(byItself(`/admin-api/support/tickets/${number}/live?doing=${doing}`))
    setLive((was) => (was.here === got.here && was.typing === got.typing ? was : { here: got.here, typing: got.typing }))
    if (got.stamp !== now.stamp) {
      if (now.stamp) now.moved = Date.now()
      if (document.hidden) setNews(true)
      else {
        now.stamp = got.stamp
        setNews(false)
        again()
      }
    }
    return (now.wait = document.hidden ? 15_000 : got.here || Date.now() - now.moved < 60_000 ? 2000 : 8000)
  })
  useEffect(() => {
    at.current.typed = writing ? Date.now() : 0
    if (writing && at.current.wait > 2000) kick.current()
  }, [writing, kick])
  return { ...live, news }
}
