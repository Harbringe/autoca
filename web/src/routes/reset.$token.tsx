import { createFileRoute } from '@tanstack/react-router'
import { ResetScreen } from '@/features/auth/ResetScreen'

export const Route = createFileRoute('/reset/$token')({ component: Reset })

function Reset() {
  const { token } = Route.useParams()
  return <ResetScreen token={token} />
}
