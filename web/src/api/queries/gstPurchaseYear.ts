// A GSTIN's purchases over a whole financial year against GSTR-2B.

import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import type { components } from '@/api/schema'
import { V1 } from './clients'
import { gstKeys } from './gst'

type Schemas = components['schemas']
export type PurchaseYear = Schemas['PurchaseYear']
export type PurchaseYearPeriod = Schemas['PurchaseYearPeriod']
export type PurchaseYearLine = Schemas['PurchaseYearLine']
export type PurchaseYearTotal = Schemas['PurchaseYearTotal']

const base = (clientId: string, registration: string) => `${V1}/clients/${clientId}/gst/registrations/${registration}/purchase-year/`

export const purchaseYear = (clientId: string, registration: string, fy: number) =>
  queryOptions({
    queryKey: ['client', clientId, 'gst', 'purchase-year', registration, fy] as const,
    queryFn: () => raw.get<PurchaseYear>(base(clientId, registration), { fy }),
    enabled: registration !== '',
    // It is worked out from the books and every month's reconciliation, any of which may have changed on another screen.
    staleTime: 0,
  })

/** One return period's GSTR-2B from the portal. The year is read again by the caller, once it has fetched all it wants. */
export function useFetchPeriod(clientId: string, registration: string) {
  const queryClient = useQueryClient()
  return {
    fetch: useMutation({ mutationFn: (month: string) => raw.post<Schemas['PurchaseYearFetched']>(`${base(clientId, registration)}${month}/fetch/`) }),
    /** The year, the list of monthly runs, any of them that is open, and whether the GSTIN is still signed in. */
    refresh: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['client', clientId, 'gst', 'purchase-year', registration] }),
        queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) }),
        queryClient.invalidateQueries({ queryKey: ['client', clientId, 'gst', 'run'] }),
        queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) }),
      ]),
  }
}

export const purchaseYearExport = (clientId: string, registration: string, fy: number) => raw.blob(`${base(clientId, registration)}export/?fy=${fy}`)
