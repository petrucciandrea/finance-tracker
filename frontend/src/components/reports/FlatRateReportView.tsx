import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ReportLayout } from '@/components/reports/ReportLayout'
import { Figure, headRowClass, numClass, rowClass, tableClass, tdClass, thClass } from '@/components/reports/parts'
import { Card } from '@/components/ui/Card'
import { ErrorBlock, LoadingBlock } from '@/components/ui/EmptyState'
import { useFlatRateReport } from '@/hooks/useReports'
import { apiErrorMessage } from '@/lib/apiError'
import { taxLineLabel } from '@/lib/flatRate'
import { formatAmount, formatFullDate, formatNumericDate, formatPercent, toNumber } from '@/lib/format'
import type { FlatRateReport } from '@/types'

const EUR = 'EUR' // the regime's currency, whatever the base
const fieldLabel = 'flex min-w-0 flex-col gap-1 text-[12px] font-bold text-ink-3'

const ratePercent = (rate: string | null | undefined) => formatPercent(rate == null ? null : toNumber(rate) * 100, { digits: 2 })

export function FlatRateReportView() {
  const [thisYear] = useState(() => new Date().getFullYear())
  const [params, setParams] = useSearchParams()
  const requested = Number(params.get('year'))
  const year = Number.isInteger(requested) && requested >= 2000 && requested <= thisYear + 1 ? requested : thisYear
  const years = Array.from({ length: 8 }, (_, i) => thisYear - i)

  const apiParams = { year }
  const report = useFlatRateReport(apiParams)
  const data = report.data

  const controls = (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <label className={fieldLabel}>
        Anno fiscale
        <select
          value={year}
          onChange={(e) =>
            setParams(
              (prev) => {
                const next = new URLSearchParams(prev)
                next.set('year', e.target.value)
                return next
              },
              { replace: true },
            )
          }
          className="field text-[14px] font-normal"
        >
          {years.map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </select>
      </label>
    </div>
  )

  return (
    <ReportLayout
      type="flat-rate"
      title="P.IVA forfettaria"
      scope={data ? `Anno ${year} · dati al ${formatFullDate(data.summary.as_of)}` : `Anno ${year}`}
      controls={controls}
      csvParams={apiParams}
      generatedAt={data?.generated_at}
    >
      {report.isLoading ? (
        <LoadingBlock />
      ) : report.isError ? (
        <ErrorBlock>{apiErrorMessage(report.error, 'Report non disponibile. Riprova.')}</ErrorBlock>
      ) : data ? (
        <FlatRateBody report={data} />
      ) : null}
    </ReportLayout>
  )
}

function FlatRateBody({ report }: { report: FlatRateReport }) {
  const { figures, params } = report.summary
  const lines: { label: string; value: string; strong?: boolean }[] = [
    { label: 'Ricavi incassati (compensi, rivalsa INPS e bollo addebitato)', value: figures.revenue, strong: true },
    { label: `Reddito imponibile (coefficiente ${ratePercent(params.profitability_coefficient)})`, value: figures.taxable_base },
    { label: `INPS gestione separata (${ratePercent(params.inps_rate)})`, value: figures.inps },
    { label: 'INPS versata nell’anno, dedotta dall’imponibile', value: figures.inps_deducted },
    { label: `Imposta sostitutiva (${ratePercent(params.substitute_tax_rate)})`, value: figures.substitute_tax },
    { label: 'Totale imposta + INPS dell’anno', value: figures.liability, strong: true },
    { label: 'Acconti dovuti nell’anno (sull’anno precedente)', value: figures.advances_due },
    { label: 'Versato per l’anno (imposta + INPS)', value: figures.paid },
    { label: 'Bollo dovuto sulle fatture dell’anno', value: figures.stamp_duty },
    { label: 'Bollo versato', value: figures.stamp_duty_paid },
  ]

  return (
    <>
      <Card className="break-inside-avoid">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
          <Figure label="Ricavi incassati" value={figures.revenue} currency={EUR} />
          <Figure label="Imposta + INPS" value={figures.liability} currency={EUR} />
          <Figure label="Versato per l’anno" value={figures.paid} currency={EUR} />
          <Figure label="Fatture da incassare" value={figures.outstanding} currency={EUR} />
        </dl>
        <p className="mt-3 text-[12px] text-ink-3">
          Principio di cassa: contano le fatture incassate nell’anno, qualunque sia la data di emissione. Gli importi dell’anno in
          corso sono stime che cambiano con i prossimi incassi.
        </p>
      </Card>

      <Card title="Calcolo dell’anno" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <tbody>
            {lines.map((line) => (
              <tr key={line.label} className={rowClass}>
                <td className={`${tdClass} ${line.strong ? 'font-bold' : ''}`}>{line.label}</td>
                <td className={`${numClass} ${line.strong ? 'font-bold' : ''}`}>{formatAmount(line.value, EUR)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title={`Fatture (${report.invoices.length})`} padded={false} className="overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Numero</th>
              <th className={thClass}>Cliente</th>
              <th className={thClass}>Emessa</th>
              <th className={thClass}>Incassata</th>
              <th className={`${thClass} text-right`}>Totale</th>
              <th className={`${thClass} text-right`}>Imponibile</th>
              <th className={`${thClass} text-right`}>Imposta</th>
              <th className={`${thClass} text-right`}>INPS</th>
            </tr>
          </thead>
          <tbody>
            {report.invoices.map((invoice) => {
              // Issued this year but taxed in another (or not collected yet).
              const otherYear = invoice.fiscal_year !== report.year
              return (
                <tr key={invoice.id} className={rowClass}>
                  <td className={tdClass}>{invoice.number ?? '—'}</td>
                  <td className={tdClass}>{invoice.client}</td>
                  <td className={`${tdClass} tabular-nums`}>{formatNumericDate(invoice.issue_date)}</td>
                  <td className={`${tdClass} tabular-nums`}>
                    {invoice.collected_on ? formatNumericDate(invoice.collected_on) : <span className="text-warn">da incassare</span>}
                  </td>
                  <td className={numClass}>{formatAmount(invoice.total, EUR)}</td>
                  {otherYear ? (
                    <td colSpan={3} className={`${tdClass} text-right text-[12px] text-ink-3`}>
                      {invoice.collected_on ? `tassata nel ${invoice.fiscal_year}` : 'tassata all’incasso'}
                    </td>
                  ) : (
                    <>
                      <td className={numClass}>{formatAmount(invoice.taxable_base, EUR)}</td>
                      <td className={numClass}>{formatAmount(invoice.substitute_tax, EUR)}</td>
                      <td className={numClass}>{formatAmount(invoice.inps, EUR)}</td>
                    </>
                  )}
                </tr>
              )
            })}
            {report.invoices.length === 0 && (
              <tr>
                <td colSpan={8} className={`${tdClass} text-ink-3`}>
                  Nessuna fattura emessa o incassata nell’anno.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <p className="px-4 pt-2 pb-3 text-[12px] text-ink-3 sm:px-5">
          Imposta e INPS per fattura sono lordi: la deduzione dell’INPS versata si applica solo sul totale dell’anno.
        </p>
      </Card>

      <Card title="F24" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Data</th>
              <th className={thClass}>Tributo</th>
              <th className={thClass}>Stato</th>
              <th className={`${thClass} text-right`}>Importo</th>
            </tr>
          </thead>
          <tbody>
            {report.payments.map((payment) => (
              <tr key={payment.id} className={rowClass}>
                <td className={`${tdClass} tabular-nums`}>{formatNumericDate(payment.paid_on)}</td>
                <td className={tdClass}>{taxLineLabel(payment)}</td>
                <td className={tdClass}>{payment.status === 'paid' ? 'Pagato' : <span className="text-warn">Programmato</span>}</td>
                <td className={numClass}>{formatAmount(payment.amount, EUR)}</td>
              </tr>
            ))}
            {report.payments.length === 0 && (
              <tr>
                <td colSpan={4} className={`${tdClass} text-ink-3`}>
                  Nessun F24 registrato per l’anno.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>
    </>
  )
}
