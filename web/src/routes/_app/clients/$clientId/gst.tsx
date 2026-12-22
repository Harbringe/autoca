import { createFileRoute } from '@tanstack/react-router'
import { ClientGst } from '@/features/gst/ClientGst'

const id = (value: unknown) => (typeof value === 'string' && /^[0-9a-f-]{32,36}$/i.test(value) ? value : undefined)

export const Route = createFileRoute('/_app/clients/$clientId/gst')({
  // `?run=` is the purchase run being looked at; `?sales=` the sales reconciliation, for the year or one return period, of the GSTIN
  // whose id is in `?gstin=`; `?purchases=year` the whole year's purchases of that GSTIN. Anything else is dropped.
  validateSearch: (search: Record<string, unknown>): { run?: string; sales?: string; purchases?: 'year'; gstin?: string; refresh?: string } => ({
    run: id(search.run),
    sales: typeof search.sales === 'string' && /^(year|\d{4}-(0[1-9]|1[0-2]))$/.test(search.sales) ? search.sales : undefined,
    purchases: search.purchases === 'year' ? 'year' : undefined,
    gstin: id(search.gstin),
    // A bill was corrected for this reconciliation: its register is taken from the books again, once.
    refresh: id(search.refresh),
  }),
  component: Screen,
})

function Screen() {
  const { clientId } = Route.useParams()
  const { run, sales, purchases, gstin, refresh } = Route.useSearch()
  return <ClientGst clientId={clientId} runId={run} sales={sales} purchases={purchases} registration={gstin} refresh={refresh} />
}
