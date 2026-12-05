import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { raw } from '@/api/client'
import { messageOf } from '@/api/errors'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { AuthLayout } from './AuthLayout'

/** Opened from a password reset link. The second sign-in step stays as it was. */
export function ResetScreen({ token }: { token: string }) {
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  // A POST with the token in the body: it is a credential, and URLs are logged.
  const reset = useMutation({ mutationFn: () => raw.post('/auth/reset/', { token, password }) })
  const canSubmit = password.length > 0 && password === again

  function submit(event: FormEvent) {
    event.preventDefault()
    if (canSubmit) reset.mutate()
  }

  if (reset.isSuccess) {
    return (
      <AuthLayout title="Done" subtitle="Your password has been changed.">
        <a className="text-sm text-link underline" href="/">
          Sign in
        </a>
      </AuthLayout>
    )
  }

  return (
    <AuthLayout title="Choose a new password" subtitle="At least 12 characters. A phrase is easiest to remember.">
      <form onSubmit={submit} className="grid gap-4" noValidate>
        <Field label="New password">
          {(props) => <Input {...props} type="password" autoComplete="new-password" autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        <Field label="Type it again" error={again && again !== password ? 'The two do not match.' : undefined}>
          {(props) => <Input {...props} type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />}
        </Field>
        {reset.error && (
          <p role="alert" className="text-sm text-destructive">
            {messageOf(reset.error)}
          </p>
        )}
        <Button type="submit" size="lg" loading={reset.isPending} disabled={!canSubmit}>
          Change password
        </Button>
      </form>
    </AuthLayout>
  )
}
