import { createFileRoute } from '@tanstack/react-router'
import { DayBookScreen } from '@/features/daybook/DayBookScreen'

export const Route = createFileRoute('/_app/clients/$clientId/daybook')({
  validateSearch: (search: Record<string, unknown>): { entry?: string } => (typeof search.entry === 'string' ? { entry: search.entry } : {}),
  component: Screen,
})

function Screen() {
  const { clientId } = Route.useParams()
  const { entry } = Route.useSearch()
  return <DayBookScreen key={entry ?? ''} clientId={clientId} only={entry} />
}
