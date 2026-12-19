// Records of one client that look like one thing kept twice, and making them one.

import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import { clientKeys, useInvalidateClient, V1 } from './clients'
import { stockItems } from './stockItems'

export type DuplicateKind = 'party' | 'item' | 'ledger'
export interface Duplicate {
  kind: DuplicateKind
  keep: { id: string; name: string; note?: string }
  others: { id: string; name: string; note?: string }[]
  sure: boolean
  why: string
}

const base = (clientId: string) => `${V1}/clients/${clientId}/duplicates/`

export const duplicates = (clientId: string) =>
  queryOptions({ queryKey: [...clientKeys.one(clientId), 'duplicates'], queryFn: async () => (await raw.get<{ duplicates: Duplicate[] }>(base(clientId))).duplicates })

export function useMerge(clientId: string) {
  const invalidate = useInvalidateClient(clientId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { kind: DuplicateKind; keep: string; others: string[] }) => raw.post<{ merged: number; entries: number }>(`${base(clientId)}merge/`, body),
    onSuccess: () => Promise.all([invalidate(), queryClient.invalidateQueries({ queryKey: stockItems(clientId).queryKey })]),
  })
}
