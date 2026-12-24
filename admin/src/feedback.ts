// Showing that a press was felt: which button is working, whether anything is being fetched, and how a change ended. And what each screen
// last showed, so going back to one draws it at once while it is read again.

/** Long enough for the page to turn what somebody did into a request. */
const JUST_NOW = 600
/** Asked by the page itself every few seconds. Nobody pressed anything, so nothing is shown. */
const BY_ITSELF = /\/support\/(pulse|tickets\/\d+\/live)/

let pressed: { button: HTMLButtonElement; at: number } | null = null
let acted = -Infinity
const act = () => { acted = performance.now() }

addEventListener('click', (event) => {
  const button = event.target instanceof Element ? event.target.closest('button') : null
  if (button?.dataset.sending) {
    // Still working on the first press: a second one must not send the change twice.
    event.preventDefault()
    event.stopPropagation()
    return
  }
  act()
  if (button) pressed = { button, at: acted }
}, true)
addEventListener('input', act, true)
addEventListener('hashchange', act, true)

let open = 0
const watchers = new Set<() => void>()
const count = (by: number) => {
  open += by
  watchers.forEach((w) => w())
}
export const isWorking = () => open > 0
export function onWorking(watcher: () => void): () => void {
  watchers.add(watcher)
  return () => void watchers.delete(watcher)
}

/** Called as a request starts; call what it returns when the request ends. A change also marks the button that sent it. */
export function working(path: string, change: boolean): () => void {
  const now = performance.now()
  if (!change && (BY_ITSELF.test(path) || now - acted > JUST_NOW)) return () => {}
  const button = change && pressed && now - pressed.at < JUST_NOW ? pressed.button : null
  if (button) {
    button.dataset.sending = '1'
    button.setAttribute('aria-busy', 'true')
  }
  count(1)
  return () => {
    count(-1)
    if (!button) return
    delete button.dataset.sending
    button.removeAttribute('aria-busy')
  }
}

export interface Told {
  message: string
  bad: boolean
}
const TOLD = 'told'
export const tell = (message: string, bad = false) => void dispatchEvent(new CustomEvent<Told>(TOLD, { detail: { message, bad } }))
export function onTold(hear: (told: Told) => void): () => void {
  const heard = (e: Event) => hear((e as CustomEvent<Told>).detail)
  addEventListener(TOLD, heard)
  return () => removeEventListener(TOLD, heard)
}

// Kept in memory only, and dropped whenever anything is changed or anybody signs in or out.
const kept = new Map<string, unknown>()
let age = 0
export const recall = <T>(key: string) => kept.get(key) as T | undefined
export const keepingAge = () => age
/** ``since``: the age when it was asked for. An answer from before a change is not kept. */
export function keep(key: string, value: unknown, since: number) {
  if (since === age) kept.set(key, value)
}
export function forget() {
  age += 1
  kept.clear()
}
