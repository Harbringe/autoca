import { useEffect, useRef, useState } from 'react'
import { ApiError } from '@/api/errors'
import type { Live } from '@/api/queries/support'

/** Nothing pressed for this long, and the person is not said to be here. */
const AWAY = 180_000

/**
 * Keeps an open conversation current. It asks a small question every two seconds while people are talking, less often when nobody is,
 * and loads the ticket only when the answer has changed. With the window out of sight it goes on slowly, and says there is something
 * new without loading it, so nothing is marked as read that nobody has seen.
 */
export function useLive(ask: (doing: string) => Promise<Live>, refresh: () => void, writing: string) {
  const [live, setLive] = useState<Omit<Live, 'stamp'>>({ here: null, typing: false })
  const [news, setNews] = useState(false)
  const latest = useRef({ ask, refresh })
  latest.current = { ask, refresh }
  const typed = useRef(0)
  const kick = useRef(() => {})
  useEffect(() => {
    if (!writing) return void (typed.current = 0)
    typed.current = Date.now()
    kick.current()
  }, [writing])
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    let asking = false
    let stamp = ''
    let pressed = Date.now()
    let moved = Date.now()
    let next = 0
    async function turn() {
      if (stopped || asking) return
      asking = true
      clearTimeout(timer)
      const hidden = document.hidden
      let wait = 8000
      try {
        const got = await latest.current.ask(hidden || Date.now() - pressed > AWAY ? '' : Date.now() - typed.current < 4000 ? 'typing' : 'here')
        if (stopped) return
        setLive((was) => (was.here === got.here && was.typing === got.typing ? was : { here: got.here, typing: got.typing }))
        if (got.stamp !== stamp) {
          if (stamp) moved = Date.now()
          if (document.hidden) setNews(true)
          else {
            stamp = got.stamp
            setNews(false)
            latest.current.refresh()
          }
        }
        wait = document.hidden ? 15_000 : got.here || Date.now() - moved < 60_000 ? 2000 : 8000
      } catch (e) {
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) stopped = true
      } finally {
        asking = false
      }
      next = Date.now() + wait
      if (!stopped) timer = setTimeout(() => void turn(), wait)
    }
    kick.current = () => next - Date.now() > 2000 && void turn()
    const press = () => (pressed = Date.now())
    const seen = () => void turn()
    addEventListener('pointerdown', press)
    addEventListener('keydown', press)
    document.addEventListener('visibilitychange', seen)
    void turn()
    return () => {
      stopped = true
      clearTimeout(timer)
      removeEventListener('pointerdown', press)
      removeEventListener('keydown', press)
      document.removeEventListener('visibilitychange', seen)
    }
  }, [])
  return { ...live, news }
}
