import { createFileRoute } from '@tanstack/react-router'
import { SameCard } from '@/features/duplicates/SameCard'
import { StockItemsScreen } from '@/features/stock/StockItemsScreen'
import { useSession } from '@/session/session'

export const Route = createFileRoute('/_app/clients/$clientId/stock')({
  component: Screen,
})

function Screen() {
  const { clientId } = Route.useParams()
  const { can } = useSession()
  return (
    <div className="grid gap-4">
      <SameCard clientId={clientId} kind="item" />
      <StockItemsScreen clientId={clientId} mayEdit={can('ledger.manage')} />
    </div>
  )
}
