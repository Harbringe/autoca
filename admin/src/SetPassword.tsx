import { useState, type FormEvent } from 'react'
import { post } from './api'
import { Problem } from './ui'

/** Where a support person's one-time link lands. */
export function SetPassword({ token, onDone }: { token: string; onDone: () => void }) {
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  async function save(event: FormEvent) {
    event.preventDefault()
    if (password !== again) return setError('The two passwords are not the same.')
    setError('')
    try {
      await post('/auth/reset/', { token, password })
      setDone(true)
    } catch (e) {
      setError((e as Error).message)
    }
  }
  if (done)
    return (
      <div className="panel gate">
        <h1>Password saved</h1>
        <p className="muted">Sign in with it. You will then set up two-step sign-in with an authenticator app.</p>
        <button className="primary" onClick={onDone}>Go to sign in</button>
      </div>
    )
  return (
    <form className="panel gate" onSubmit={(e) => void save(e)}>
      <h1>Choose a password</h1>
      <label>
        New password
        <input type="password" autoComplete="new-password" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />
      </label>
      <label>
        The same again
        <input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} />
      </label>
      <Problem message={error} />
      <button className="primary">Save password</button>
    </form>
  )
}
