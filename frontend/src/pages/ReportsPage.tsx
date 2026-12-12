import type { ReactNode } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { FlatRateReportView } from '@/components/reports/FlatRateReportView'
import { NetWorthReportView } from '@/components/reports/NetWorthReportView'
import { SummaryReportView } from '@/components/reports/SummaryReportView'
import { TransactionsReportView } from '@/components/reports/TransactionsReportView'
import { PageHeader } from '@/components/ui/PageHeader'
import { useAuth } from '@/hooks/useAuth'
import { REPORTS, reportInfo } from '@/lib/reports'
import type { ReportType } from '@/types'

const VIEWS: Partial<Record<ReportType, () => ReactNode>> = {
  transactions: () => <TransactionsReportView />,
  summary: () => <SummaryReportView />,
  'net-worth': () => <NetWorthReportView />,
  'flat-rate': () => <FlatRateReportView />,
}

export function ReportsIndexPage() {
  const { user } = useAuth()
  const reports = REPORTS.filter((r) => !r.flatRateOnly || user?.work_type === 'flat_rate')
  return (
    <>
      <PageHeader title="Report" subtitle="Documenti calcolati al momento: da stampare, salvare in PDF o scaricare in CSV" />
      <ul className="grid gap-3 sm:grid-cols-2">
        {reports.map((report) => (
          <li key={report.type}>
            <Link
              to={`/reports/${report.type}`}
              className="flex h-full flex-col gap-1.5 rounded-[14px] border border-line bg-card px-4 py-4 hover:border-accent sm:px-5"
            >
              <span className="text-[15px] font-extrabold text-ink">{report.title}</span>
              <span className="text-[13px] text-ink-2">{report.description}</span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  )
}

export function ReportPage() {
  const { type } = useParams()
  const info = reportInfo(type)
  const view = info && VIEWS[info.type]
  if (!view) return <Navigate to="/reports" replace />
  return <>{view()}</>
}
