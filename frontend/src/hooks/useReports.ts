import { useQuery } from '@tanstack/react-query'
import * as reportsApi from '@/api/reports'
import type { FlatRateReportParams, NetWorthReportParams, SummaryReportParams, TransactionsReportParams } from '@/types'

// Not under the resources' own keys: a report is read on demand and refetched
// when its page opens, rather than kept in step by every mutation.
const REPORTS_KEY = ['reports'] as const

export function useTransactionsReport(params: TransactionsReportParams) {
  return useQuery({
    queryKey: [...REPORTS_KEY, 'transactions', params],
    queryFn: () => reportsApi.getTransactionsReport(params),
    staleTime: 0,
  })
}

export function useSummaryReport(params: SummaryReportParams) {
  return useQuery({
    queryKey: [...REPORTS_KEY, 'summary', params],
    queryFn: () => reportsApi.getSummaryReport(params),
    staleTime: 0,
  })
}

export function useNetWorthReport(params: NetWorthReportParams) {
  return useQuery({
    queryKey: [...REPORTS_KEY, 'net-worth', params],
    queryFn: () => reportsApi.getNetWorthReport(params),
    staleTime: 0,
  })
}

export function useFlatRateReport(params: FlatRateReportParams) {
  return useQuery({
    queryKey: [...REPORTS_KEY, 'flat-rate', params],
    queryFn: () => reportsApi.getFlatRateReport(params),
    staleTime: 0,
  })
}
