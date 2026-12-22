import { useEffect, useState, type FormEvent } from 'react'
import { post } from './api'
import { Problem } from './ui'

type Step = 'password' | 'enrol' | 'code'

export function SignIn({ onDone, start = 'password' }: { onDone: () => void; start?: Step }) {
  const [step, setStep] = useState<Step>(start)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [setupKey, setSetupKey] = useState('')
  const [error, setError] = useState('')

  async function run(work: () => Promise<void>) {
    setError('')
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  async function enrol() {
    const { provisioningUri } = await post<{ provisioningUri: string }>('/auth/mfa/setup/')
    setSetupKey(new URL(provisioningUri).searchParams.get('secret') ?? '')
    setStep('enrol')
  }

  // A session that stopped after the password, with no authenticator yet, starts at enrolment.
  useEffect(() => {
    if (start === 'enrol') void run(enrol)
  }, [])

  function submit(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      if (step === 'password') {
        const { mfa } = await post<{ mfa: 'verify' | 'setup' | null }>('/auth/login/', { email, password })
        setPassword('')
        if (mfa === 'setup') await enrol()
        else if (mfa === 'verify') setStep('code')
        else onDone()
      } else {
        await post('/auth/mfa/verify/', { token: code })
        onDone()
      }
    })
  }

  return (
    <form className="panel gate" onSubmit={submit}>
      <h1>AutoCA admin</h1>
      {step === 'password' ? (
        <>
          <p className="muted">For the platform owner and support staff.</p>
          <label>
            Email
            <input type="email" autoComplete="username" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>
            Password
            <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
        </>
      ) : (
        <>
          {step === 'enrol' && (
            <p>
              Add this key to your authenticator app, then enter the code it shows: <code>{setupKey}</code>
            </p>
          )}
          <label>
            6-digit code
            <input inputMode="numeric" autoComplete="one-time-code" required autoFocus value={code} onChange={(e) => setCode(e.target.value)} />
          </label>
        </>
      )}
      <Problem message={error} />
      <button className="primary">{step === 'password' ? 'Continue' : 'Sign in'}</button>
    </form>
  )
}
