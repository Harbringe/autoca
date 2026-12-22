// GST reconciliation: the registrations a client holds, its runs, and one run's report.
//
// Every step that changes a run (upload, match, decide, sign off) answers with the whole report, so
// the answer is written straight into the run's cache entry instead of being fetched again.

import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { raw } from '@/api/client'
import type { components } from '@/api/schema'
import type { GstReport, GstRegistration, GstRun, GstinCheck, Page } from '@/api/types'
import { V1 } from './clients'

export const gstKeys = {
  registrations: (clientId: string) => ['client', clientId, 'gst', 'registrations'] as const,
  runs: (clientId: string) => ['client', clientId, 'gst', 'runs'] as const,
  run: (clientId: string, runId: string) => ['client', clientId, 'gst', 'run', runId] as const,
}

const base = (clientId: string) => `${V1}/clients/${clientId}/gst`

export const gstRegistrations = (clientId: string) =>
  queryOptions({
    queryKey: gstKeys.registrations(clientId),
    // Paginated on the wire; a client holds a handful of GSTINs, so one big page is the list.
    queryFn: async () => (await raw.get<Page<GstRegistration>>(`${base(clientId)}/registrations/`, { page_size: 100 })).results,
  })

export const gstRuns = (clientId: string) =>
  queryOptions({
    queryKey: gstKeys.runs(clientId),
    queryFn: () => raw.get<GstRun[]>(`${base(clientId)}/runs/`),
  })

export const gstRun = (clientId: string, runId: string) =>
  queryOptions({
    queryKey: gstKeys.run(clientId, runId),
    queryFn: () => raw.get<GstReport>(`${base(clientId)}/runs/${runId}/`),
  })

/** The GST screens' writes. Each returns the run's new report. */
export function useGstActions(clientId: string) {
  const queryClient = useQueryClient()
  const keep = (report: GstReport) => {
    queryClient.setQueryData(gstKeys.run(clientId, report.id), report)
    // The runs list shows each run's status; the firm landing shows the latest run per client.
    void queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) })
    return report
  }

  return {
    addRegistration: useMutation({
      mutationFn: (body: { gstin: string; registration_type: 'regular' | 'composition' | 'other'; filing_frequency?: GstRegistration['filing_frequency'] }) =>
        raw.post<GstRegistration>(`${base(clientId)}/registrations/`, body),
      onSuccess: () => void queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) }),
    }),
    /** Monthly or quarterly (QRMP): which return months it has, and how much of the books a quarter-end run reads. */
    setFilingFrequency: useMutation({
      mutationFn: ({ id, filing_frequency }: { id: string; filing_frequency: GstRegistration['filing_frequency'] }) =>
        raw.patch<GstRegistration>(`${base(clientId)}/registrations/${id}/`, { filing_frequency }),
      onSuccess: () => {
        void queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) })
        void queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) })
      },
    }),
    /** Take a GSTIN off the list. It is hidden, not erased: its runs come back if it is added again. */
    removeRegistration: useMutation({
      mutationFn: (id: string) => raw.delete(`${base(clientId)}/registrations/${id}/`),
      onSuccess: () => {
        void queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) })
        void queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) })
      },
    }),
    /** Delete a draft run nobody has decided anything on; the server refuses (409) a signed-off run or one with a decision. */
    deleteRun: useMutation({
      mutationFn: (id: string) => raw.delete(`${base(clientId)}/runs/${id}/`),
      onSuccess: (_done, id) => {
        queryClient.removeQueries({ queryKey: gstKeys.run(clientId, id) })
        void queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) })
      },
    }),
    newRun: useMutation({
      mutationFn: (body: { registration: string; period: string }) => raw.post<GstReport>(`${base(clientId)}/runs/`, body),
      onSuccess: keep,
    }),
    upload: useMutation({
      mutationFn: async ({ runId, which, file }: { runId: string; which: 'register' | 'portal'; file: File }) => {
        const form = new FormData()
        form.set('file', file)
        return raw.post<{ rows: number; run: GstReport }>(`${base(clientId)}/runs/${runId}/${which}/`, form)
      },
      onSuccess: (result) => keep(result.run),
    }),
    // The register as the books hold it: the month's purchase bills, instead of a file.
    fromBooks: useMutation({
      mutationFn: (runId: string) =>
        raw.post<{ rows: number; unassigned: number; run: GstReport }>(`${base(clientId)}/runs/${runId}/register-from-books/`),
      onSuccess: (result) => keep(result.run),
    }),
    match: useMutation({
      mutationFn: (runId: string) => raw.post<GstReport>(`${base(clientId)}/runs/${runId}/reconcile/`),
      onSuccess: keep,
    }),
    decide: useMutation({
      mutationFn: ({ runId, ...body }: { runId: string; match: string; kind: string; note: string }) =>
        raw.post<GstReport>(`${base(clientId)}/runs/${runId}/decisions/`, body),
      onSuccess: keep,
    }),
    /** Correct a bill of the uploaded register (`rowId`), or add one it left out. Answers with the run matched again. */
    changeRow: useMutation({
      mutationFn: ({ runId, rowId, body }: { runId: string; rowId: string | null; body: components['schemas']['RegisterRowRequest'] & { credit_note?: boolean; rcm?: boolean } }) => {
        const url = `${base(clientId)}/runs/${runId}/register-rows/`
        return rowId ? raw.put<GstReport>(`${url}${rowId}/`, body) : raw.post<GstReport>(url, body)
      },
      onSuccess: (report) => {
        void queryClient.invalidateQueries({ queryKey: ['client', clientId, 'gst', 'purchase-year'] })
        return keep(report)
      },
    }),
    signOff: useMutation({
      mutationFn: (runId: string) => raw.post<GstReport>(`${base(clientId)}/runs/${runId}/sign-off/`),
      onSuccess: keep,
    }),
  }
}

/** The Excel working paper. Returns the file and the name the server gave it. */
export const gstExport = (clientId: string, runId: string) => raw.blob(`${base(clientId)}/runs/${runId}/export/`)

/** Signing a GSTIN in to the GST portal (an OTP to the taxpayer) and fetching GSTR-2B through that session. */
export function usePortalActions(clientId: string) {
  const queryClient = useQueryClient()
  const registrations = () => void queryClient.invalidateQueries({ queryKey: gstKeys.registrations(clientId) })
  return {
    sendOtp: useMutation({
      mutationFn: ({ id, username }: { id: string; username: string }) => raw.post<void>(`${base(clientId)}/registrations/${id}/portal/otp/`, { username }),
    }),
    connect: useMutation({
      mutationFn: ({ id, username, otp }: { id: string; username: string; otp: string }) =>
        raw.post<GstRegistration>(`${base(clientId)}/registrations/${id}/portal/verify/`, { username, otp }),
      onSuccess: registrations,
    }),
    disconnect: useMutation({
      mutationFn: (id: string) => raw.delete(`${base(clientId)}/registrations/${id}/portal/`),
      onSuccess: registrations,
    }),
    fetch: useMutation({
      mutationFn: (runId: string) => raw.post<{ rows: number; run: GstReport }>(`${base(clientId)}/runs/${runId}/portal-fetch/`),
      onSuccess: (result) => {
        queryClient.setQueryData(gstKeys.run(clientId, result.run.id), result.run)
        void queryClient.invalidateQueries({ queryKey: gstKeys.runs(clientId) })
      },
      // A session that has ended is found out by trying: the registration's flag is then stale.
      onError: registrations,
    }),
  }
}

/** Ask the GST portal about a party's GSTIN (or a typed one). Informs only; nothing in the books changes. */
export function useGstinCheck(clientId: string) {
  return useMutation({
    mutationFn: (body: { party?: string; gstin?: string; refresh?: boolean }) => raw.post<GstinCheck>(`${base(clientId)}/gstin-check/`, body),
  })
}
