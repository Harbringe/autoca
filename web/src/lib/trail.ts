// What the app remembers for a support ticket: the last few pages, requests the server refused, and errors in the page.
//
// Addresses and codes only. The server's sentences are left out, because they can name a client or a figure. It is held in memory
// for the person signed in, and leaves this computer only when they send a ticket, where they are shown what goes.

export interface Failure {
  at: string
  method: string
  path: string
  status: number
  code: string
  id: string
}

let pages: string[] = []
let failures: Failure[] = []
let crashes: string[] = []

export function notePage(path: string): void {
  if (path.startsWith('/support') || pages.at(-1) === path) return
  pages = [...pages, path].slice(-8)
}

export function noteFailure(failure: Omit<Failure, 'at'>): void {
  if (failure.status === 401 || failure.path.includes('/support/')) return
  failures = [...failures, { ...failure, at: new Date().toISOString() }].slice(-10)
}

export function noteCrash(error: unknown): void {
  // A refused request is already kept above, without its wording.
  if (!(error instanceof Error) || error.name === 'ApiError' || error.name === 'AbortError') return
  crashes = [...crashes, `${error.name}: ${error.message}`.slice(0, 300)].slice(-5)
}

export function watchCrashes(): void {
  window.addEventListener('error', (e) => noteCrash(e.error))
  window.addEventListener('unhandledrejection', (e) => noteCrash(e.reason))
}

export function forgetTrail(): void {
  pages = []
  failures = []
  crashes = []
}

/** Which build of the app this is: the entry file's name carries a hash. */
const build = () => /([^/]+)\.js/.exec(document.querySelector<HTMLScriptElement>('script[type=module][src]')?.src ?? '')?.[1] ?? 'development'

export function trail() {
  return {
    page: pages.at(-1) ?? '',
    trail: pages.slice(0, -1),
    failures,
    crashes,
    browser: navigator.userAgent,
    screen: `${screen.width} x ${screen.height}`,
    window: `${innerWidth} x ${innerHeight}`,
    language: navigator.language,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    build: build(),
  }
}
