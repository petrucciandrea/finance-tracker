import { apiClient } from './client'
import type {
  FlatRateReport,
  FlatRateReportParams,
  NetWorthReport,
  NetWorthReportParams,
  ReportType,
  SummaryReport,
  SummaryReportParams,
  TransactionsReport,
  TransactionsReportParams,
} from '@/types'

export async function getTransactionsReport(params: TransactionsReportParams): Promise<TransactionsReport> {
  const { data } = await apiClient.get<TransactionsReport>('/reports/transactions', { params })
  return data
}

export async function getSummaryReport(params: SummaryReportParams): Promise<SummaryReport> {
  const { data } = await apiClient.get<SummaryReport>('/reports/summary', { params })
  return data
}

export async function getNetWorthReport(params: NetWorthReportParams): Promise<NetWorthReport> {
  const { data } = await apiClient.get<NetWorthReport>('/reports/net-worth', { params })
  return data
}

export async function getFlatRateReport(params: FlatRateReportParams): Promise<FlatRateReport> {
  const { data } = await apiClient.get<FlatRateReport>('/reports/flat-rate', { params })
  return data
}

/** The same report as CSV, saved under the name the server gives it. */
export async function downloadReportCsv(type: ReportType, params: object): Promise<void> {
  const response = await apiClient.get<Blob>(`/reports/${type}`, {
    params: { ...params, format: 'csv' },
    responseType: 'blob',
  })
  const disposition = String(response.headers['content-disposition'] ?? '')
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? `${type}.csv`
  const url = URL.createObjectURL(response.data)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
