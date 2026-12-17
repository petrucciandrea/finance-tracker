import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ReportLayout } from '@/components/reports/ReportLayout'
import { Figure, headRowClass, numClass, rowClass, tableClass, tdClass, thClass } from '@/components/reports/parts'
import { Card } from '@/components/ui/Card'
import { ErrorBlock, LoadingBlock, Notice } from '@/components/ui/EmptyState'
import { useSummaryReport } from '@/hooks/useReports'
import { apiErrorMessage } from '@/lib/apiError'
import { formatAmount, formatMonthYear, formatPercent, toNumber } from '@/lib/format'
import { BUCKET_LABELS, bucketKept, modelLabel, sortBuckets } from '@/lib/planning'
import type { SummaryCategoryRow, SummaryReport, SummaryReportPeriod } from '@/types'

const fieldLabel = 'flex min-w-0 flex-col gap-1 text-[12px] font-bold text-ink-3'

interface CategoryGroup {
  key: string
  name: string
  total: number
  rows: SummaryCategoryRow[]
}

/** Subcategories under their parent, groups and rows by amount. */
function groupByParent(rows: SummaryCategoryRow[]): CategoryGroup[] {
  const groups = new Map<string, CategoryGroup>()
  for (const row of rows) {
    const key = row.parent_id ?? row.category_id ?? 'none'
    const name = row.parent_name ?? row.category_name ?? 'Senza categoria'
    const group = groups.get(key) ?? { key, name, total: 0, rows: [] }
    group.total += toNumber(row.amount)
    group.rows.push(row)
    groups.set(key, group)
  }
  return [...groups.values()].sort((a, b) => b.total - a.total)
}

function share(part: number, whole: number): number | null {
  return whole ? (part / whole) * 100 : null
}

function scopeText(report: SummaryReport | undefined, period: SummaryReportPeriod, value: string): string {
  const label = period === 'year' ? `Anno ${value}` : formatMonthYear(`${value}-01`)
  return report?.is_partial ? `${label} · periodo non ancora concluso` : label
}

export function SummaryReportView() {
  const [today] = useState(() => new Date())
  const [params, setParams] = useSearchParams()
  const period: SummaryReportPeriod = params.get('period') === 'year' ? 'year' : 'month'
  const thisMonth = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`
  const month = /^\d{4}-\d{2}$/.test(params.get('month') ?? '') ? params.get('month')! : thisMonth
  const year = /^\d{4}$/.test(params.get('year') ?? '') ? params.get('year')! : String(today.getFullYear())

  const apiParams = { period, date: period === 'year' ? `${year}-01-01` : `${month}-01` }
  const report = useSummaryReport(apiParams)
  const data = report.data
  const base = data?.base_currency ?? ''

  function update(key: string, value: string) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (value) next.set(key, value)
        else next.delete(key)
        return next
      },
      { replace: true },
    )
  }

  const years = Array.from({ length: 8 }, (_, i) => String(today.getFullYear() - i))

  const controls = (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <label className={fieldLabel}>
        Periodo
        <select value={period} onChange={(e) => update('period', e.target.value)} className="field text-[14px] font-normal">
          <option value="month">Mese</option>
          <option value="year">Anno</option>
        </select>
      </label>
      {period === 'month' ? (
        <label className={fieldLabel}>
          Mese
          <input type="month" value={month} onChange={(e) => update('month', e.target.value)} className="field text-[14px] font-normal" />
        </label>
      ) : (
        <label className={fieldLabel}>
          Anno
          <select value={year} onChange={(e) => update('year', e.target.value)} className="field text-[14px] font-normal">
            {years.map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  )

  return (
    <ReportLayout
      type="summary"
      title="Riepilogo"
      scope={scopeText(data, period, period === 'year' ? year : month)}
      controls={controls}
      csvParams={apiParams}
      generatedAt={data?.generated_at}
      baseCurrency={base}
    >
      {report.isLoading ? (
        <LoadingBlock />
      ) : report.isError ? (
        <ErrorBlock>{apiErrorMessage(report.error, 'Report non disponibile. Riprova.')}</ErrorBlock>
      ) : data ? (
        <SummaryBody report={data} />
      ) : null}
    </ReportLayout>
  )
}

function SummaryBody({ report }: { report: SummaryReport }) {
  const base = report.base_currency
  const spend = toNumber(report.spend_total)
  const planBase = toNumber(report.allocation.income_total)
  // Missing during the deploy window: then the base is the gross.
  const taxes = toNumber(report.allocation.income_taxes)
  const gross = report.allocation.income_gross !== undefined ? toNumber(report.allocation.income_gross) : planBase
  const outsidePlan = toNumber(report.income_total) - gross
  const groups = groupByParent(report.expense_by_category)

  return (
    <>
      <Card className="break-inside-avoid">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
          <Figure label="Entrate" value={report.income_total} currency={base} />
          <Figure label="Uscite" value={report.spend_total} currency={base} />
          <Figure label="Risparmio" value={report.savings} currency={base} />
          <Figure label="Tasso di risparmio" text={formatPercent(report.savings_rate)} />
        </dl>
        <p className="mt-3 text-[12px] text-ink-3">
          Le uscite contano solo la tua quota (le spese anticipate per altri sono crediti) e al netto dei resi; i rimborsi
          ricevuti non sono entrate. Il risparmio è calcolato sulle entrate considerate dal piano.
        </p>
      </Card>

      {taxes > 0 && (
        <Notice tone="info">
          {formatAmount(taxes, base)} {base} di imposte, contributi INPS e bollo stimati sulle fatture incassate (acconti del
          primo anno compresi) sono tolti dalle entrate: il piano lavora sulle entrate nette, {formatAmount(planBase, base)}{' '}
          {base}. Gli F24 pagati non contano tra le uscite.
        </Notice>
      )}

      {outsidePlan > 0 && (
        <Notice tone="info">
          {formatAmount(outsidePlan, base)} {base} di entrate sono in categorie escluse dal piano: contano nelle entrate, non
          nella base del risparmio.
        </Notice>
      )}

      <Card title={`Piano ${modelLabel(report.allocation.buckets)}`} className="break-inside-avoid">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Voce</th>
              <th className={`${thClass} text-right`}>Effettivo</th>
              <th className={`${thClass} text-right`}>Obiettivo</th>
              <th className={`${thClass} text-right`}>% del reddito</th>
              {!report.is_partial && <th className={`${thClass} text-right`}>Esito</th>}
            </tr>
          </thead>
          <tbody>
            {sortBuckets(report.allocation.buckets).map((bucket) => (
              <tr key={bucket.bucket} className={rowClass}>
                <td className={tdClass}>
                  {BUCKET_LABELS[bucket.bucket]} <span className="text-ink-3">({formatPercent(toNumber(bucket.percentage))})</span>
                </td>
                <td className={numClass}>{formatAmount(bucket.actual_amount, base)}</td>
                <td className={numClass}>{formatAmount(bucket.target_amount, base)}</td>
                <td className={numClass}>{formatPercent(share(toNumber(bucket.actual_amount), planBase))}</td>
                {!report.is_partial && (
                  <td className={`${numClass} font-bold ${bucketKept(bucket) ? 'text-pos' : 'text-neg'}`}>
                    {bucketKept(bucket) ? 'Rispettato' : 'Fuori piano'}
                  </td>
                )}
              </tr>
            ))}
            {toNumber(report.allocation.unclassified_amount) > 0 && (
              <tr className={rowClass}>
                <td className={tdClass}>Spese non classificate</td>
                <td className={numClass}>{formatAmount(report.allocation.unclassified_amount, base)}</td>
                <td className={numClass}>—</td>
                <td className={numClass}>{formatPercent(share(toNumber(report.allocation.unclassified_amount), planBase))}</td>
                {!report.is_partial && <td className={numClass} />}
              </tr>
            )}
          </tbody>
        </table>
        <p className="mt-3 text-[12px] text-ink-3">
          Percentuali del piano attuale. Spese classificate: {formatPercent(report.allocation.classification_coverage)} del totale.
        </p>
      </Card>

      {report.months.length > 0 && (
        <Card title="Mese per mese" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
          <table className={`${tableClass} mt-2`}>
            <thead>
              <tr className={headRowClass}>
                <th className={thClass}>Mese</th>
                <th className={`${thClass} text-right`}>Entrate (piano)</th>
                <th className={`${thClass} text-right`}>Uscite</th>
                <th className={`${thClass} text-right`}>Risparmio</th>
                <th className={`${thClass} text-right`}>Tasso</th>
              </tr>
            </thead>
            <tbody>
              {report.months.map((m) => (
                <tr key={m.month} className={rowClass}>
                  <td className={tdClass}>{formatMonthYear(m.month)}</td>
                  <td className={numClass}>{formatAmount(m.income, base)}</td>
                  <td className={numClass}>{formatAmount(m.spend, base)}</td>
                  <td className={`${numClass} ${toNumber(m.savings) < 0 ? 'text-neg' : ''}`}>{formatAmount(m.savings, base)}</td>
                  <td className={numClass}>{formatPercent(share(toNumber(m.savings), toNumber(m.income)))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <Card title="Uscite per categoria" padded={false} className="overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Categoria</th>
              <th className={`${thClass} text-right`}>Importo</th>
              <th className={`${thClass} text-right`}>% delle uscite</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => {
              const single = group.rows.length === 1 && !group.rows[0].parent_id
              return single ? (
                <tr key={group.key} className={rowClass}>
                  <td className={`${tdClass} font-bold`}>{group.name}</td>
                  <td className={numClass}>{formatAmount(group.total, base)}</td>
                  <td className={numClass}>{formatPercent(share(group.total, spend))}</td>
                </tr>
              ) : (
                [
                  <tr key={group.key} className={rowClass}>
                    <td className={`${tdClass} font-bold`}>{group.name}</td>
                    <td className={`${numClass} font-bold`}>{formatAmount(group.total, base)}</td>
                    <td className={`${numClass} font-bold`}>{formatPercent(share(group.total, spend))}</td>
                  </tr>,
                  ...group.rows
                    .sort((a, b) => toNumber(b.amount) - toNumber(a.amount))
                    .map((row) => (
                      <tr key={`${group.key}-${row.category_id}`} className={rowClass}>
                        <td className={`${tdClass} pl-7 text-ink-2`}>{row.parent_id ? row.category_name : `${group.name} (diretta)`}</td>
                        <td className={`${numClass} text-ink-2`}>{formatAmount(row.amount, base)}</td>
                        <td className={`${numClass} text-ink-2`}>{formatPercent(share(toNumber(row.amount), spend))}</td>
                      </tr>
                    )),
                ]
              )
            })}
            {groups.length === 0 && (
              <tr>
                <td colSpan={3} className={`${tdClass} text-ink-3`}>
                  Nessuna uscita nel periodo.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>

      <Card title="Entrate per categoria" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Categoria</th>
              <th className={`${thClass} text-right`}>Importo</th>
            </tr>
          </thead>
          <tbody>
            {[...report.allocation.income_breakdown]
              .sort((a, b) => toNumber(b.total_amount_base_currency) - toNumber(a.total_amount_base_currency))
              .map((row) => (
                <tr key={row.category_id ?? 'none'} className={rowClass}>
                  <td className={tdClass}>
                    {row.category_name ?? 'Senza categoria'}
                    {row.excluded_from_income_base && <span className="text-ink-3"> · fuori dal piano</span>}
                  </td>
                  <td className={numClass}>{formatAmount(row.total_amount_base_currency, base)}</td>
                </tr>
              ))}
            {report.allocation.income_breakdown.length === 0 && (
              <tr>
                <td colSpan={2} className={`${tdClass} text-ink-3`}>
                  Nessuna entrata nel periodo.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>
    </>
  )
}
