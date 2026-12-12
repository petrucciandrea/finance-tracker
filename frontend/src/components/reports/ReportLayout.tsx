import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { downloadReportCsv } from '@/api/reports'
import { Button } from '@/components/ui/Button'
import { ChevronLeftIcon } from '@/components/ui/Icon'
import { apiErrorMessage } from '@/lib/apiError'
import { formatDateTime } from '@/lib/format'
import type { ReportType } from '@/types'

interface ReportLayoutProps {
  type: ReportType
  title: string
  // What the report covers ("1 ottobre – 31 ottobre 2026 · Conto corrente"),
  // printed under the title so a sheet of paper says what it is.
  scope: ReactNode
  // The parameters form: on screen only.
  controls: ReactNode
  // The params the CSV is asked with: the same the page shows.
  csvParams: object
  generatedAt?: string
  baseCurrency?: string
  children: ReactNode
}

/**
 * Frame shared by every report: back link, parameters and the two outputs.
 * "Stampa / PDF" is the browser's own print dialog (save as PDF there): the page
 * itself is the document, so the printed copy and the screen can't differ.
 */
export function ReportLayout({
  type,
  title,
  scope,
  controls,
  csvParams,
  generatedAt,
  baseCurrency,
  children,
}: ReportLayoutProps) {
  const [downloading, setDownloading] = useState(false)
  const [csvError, setCsvError] = useState<string | null>(null)

  async function downloadCsv() {
    setDownloading(true)
    setCsvError(null)
    try {
      await downloadReportCsv(type, csvParams)
    } catch (error) {
      // A blob response carries the error envelope as a Blob: the generic text it is.
      // The page shows the real reason anyway, from the JSON query with the same params.
      setCsvError(apiErrorMessage(error, 'Download del CSV non riuscito. Riprova.'))
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="flex flex-col gap-4 print:gap-3">
      <Link to="/reports" className="link inline-flex w-fit items-center gap-1 text-[13px] print:hidden">
        <ChevronLeftIcon className="h-4 w-4" />
        Tutti i report
      </Link>

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[24px] font-extrabold tracking-[-0.02em] print:text-[20px]">{title}</h1>
          <p className="text-[13px] font-semibold text-ink-3 tabular-nums">{scope}</p>
        </div>
        <div className="flex flex-wrap gap-2 print:hidden">
          <Button variant="secondary" onClick={() => window.print()}>
            Stampa / PDF
          </Button>
          <Button variant="secondary" onClick={downloadCsv} disabled={downloading}>
            {downloading ? 'Download…' : 'Scarica CSV'}
          </Button>
        </div>
      </div>
      {csvError && (
        <p role="alert" className="text-[13px] font-bold text-neg print:hidden">
          ✕ {csvError}
        </p>
      )}

      <div className="rounded-[14px] border border-line bg-card px-4 py-4 sm:px-5 print:hidden">{controls}</div>

      {children}

      {generatedAt && (
        <p className="text-[12px] text-ink-3">
          Generato il {formatDateTime(generatedAt)}
          {baseCurrency && <> · importi convertiti in {baseCurrency} ai cambi registrati sui movimenti</>}
        </p>
      )}
    </div>
  )
}
