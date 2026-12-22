import { createFileRoute } from '@tanstack/react-router'
import { NotFound } from '@/features/shell/NotFound'
import { TicketScreen } from '@/features/support/TicketScreen'

export const Route = createFileRoute('/_app/support/$number')({ component: Screen })

function Screen() {
  const { number } = Route.useParams()
  return /^\d{1,12}$/.test(number) ? <TicketScreen key={number} number={Number(number)} /> : <NotFound />
}
