import { createFileRoute } from '@tanstack/react-router'
import { OpenItemsScreen } from '@/features/openitems/OpenItemsScreen'

export const Route = createFileRoute('/_app/clients/$clientId/open-items')({
  // An alert opens the list on its own kind of item.
  validateSearch: (search: Record<string, unknown>): { kind?: string } => ({ kind: typeof search.kind === 'string' && /^[a-z_]{1,64}$/.test(search.kind) ? search.kind : undefined }),
  component: Screen,
})

function Screen() {
  const { clientId } = Route.useParams()
  const { kind } = Route.useSearch()
  return <OpenItemsScreen key={kind ?? ''} clientId={clientId} initialKind={kind} />
}
