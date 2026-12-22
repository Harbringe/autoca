// The sales reconciliation: a GSTIN's year (books, GSTR-1, GSTR-3B), and one return period of it.

import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import type { components } from '@/api/schema'
import { V1 } from './clients'
import { gstKeys } from './gst'

type Schemas = components['schemas']
export type SalesLine = Schemas['SalesLine']
export type SalesSide = Schemas['SalesSide']
export type SalesPeriod = Schemas['SalesPeriod']
export type SalesYear = Schemas['SalesYear']
export type SalesDecisionKind = SalesLine['kinds'][number]
export type Gstr1a = Schemas['Gstr1a']
/** A period that has been fetched: everything is there. */
export type SalesRecon = Required<Schemas['SalesRecon']>

const base = (clientId: string, registration: string) => `${V1}/clients/${clientId}/gst/registrations/${registration}/sales-recon/`
const key = (clientId: string, registration: string) => ['client', clientId, 'gst', 'sales', registration] as const

export const salesYear = (clientId: string, registration: string, fy: number) =>
  queryOptions({
    queryKey: [...key(clientId, registration), 'year', fy],
    queryFn: () => raw.get<SalesYear>(base(clientId, registration), { fy }),
    enabled: registration !== '',
  })

export const salesRecon = (clientId: string, registration: string, month: string) =>
  queryOptions({
    queryKey: [...key(clientId, registration), month],
    queryFn: () => raw.get<SalesRecon | { fetched: false }>(`${base(clientId, registration)}${month}/`),
    enabled: registration !== '',
  })

export const gstr1a = (clientId: string, registration: string, month: string) =>
  queryOptions({ queryKey: [...key(clientId, registration), month, 'gstr1a'], queryFn: () => raw.get<Gstr1a>(`${base(clientId, registration)}${month}/gstr1a/`) })

export function useSalesActions(clientId: string, registration: string) {
  const queryClient = useQueryClient()
  // A fetch can also change what the other periods say: an invoice missing in one may be found in this one.
  const keep = (got: SalesRecon) => {
    queryClient.setQueryData([...key(clientId, registration), got.month], got)
    void queryClient.invalidateQueries({ queryKey: key(clientId, registration) })
  }
  return {
    fetch: useMutation({
      mutationFn: (month: string) => raw.post<SalesRecon>(`${base(clientId, registration)}${month}/fetch/`),
      onSuccess: keep,
      // A session that has ended is found out by trying: the registration's flag is then stale.
      onError: () => void queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) }),
    }),
    decide: useMutation({
      mutationFn: ({ month, ...body }: { month: string; line: string; kind: SalesDecisionKind; note: string }) =>
        raw.post<SalesRecon>(`${base(clientId, registration)}${month}/decisions/`, body),
      onSuccess: keep,
    }),
    signOff: useMutation({
      mutationFn: (month: string) => raw.post<SalesRecon>(`${base(clientId, registration)}${month}/sign-off/`),
      onSuccess: keep,
    }),
  }
}

export const salesExport = (clientId: string, registration: string, month: string) => raw.blob(`${base(clientId, registration)}${month}/export/`)
export const salesYearExport = (clientId: string, registration: string, fy: number) => raw.blob(`${base(clientId, registration)}export/?fy=${fy}`)
