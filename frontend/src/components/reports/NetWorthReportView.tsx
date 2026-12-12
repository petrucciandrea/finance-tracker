import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ReportLayout } from '@/components/reports/ReportLayout'
import { Figure, headRowClass, numClass, rowClass, tableClass, tdClass, thClass } from '@/components/reports/parts'
import { Card } from '@/components/ui/Card'
import { ErrorBlock, LoadingBlock, Notice } from '@/components/ui/EmptyState'
import { useNetWorthReport } from '@/hooks/useReports'
import { apiErrorMessage } from '@/lib/apiError'
import { formatAmount, formatFullDate, formatQuantity, toISODate, toNumber } from '@/lib/format'
import { ACCOUNT_TYPE_LABELS } from '@/lib/portfolio'
import type { NetWorthReport } from '@/types'

const fieldLabel = 'flex min-w-0 flex-col gap-1 text-[12px] font-bold text-ink-3'

export function NetWorthReportView() {
  const [today] = useState(() => toISODate(new Date()))
  const [params, setParams] = useSearchParams()
  const requested = params.get('date')
  const date = requested && /^\d{4}-\d{2}-\d{2}$/.test(requested) && requested <= today ? requested : today

  const apiParams = { date }
  const report = useNetWorthReport(apiParams)
  const data = report.data

  const controls = (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <label className={fieldLabel}>
        Alla data
        <input
          type="date"
          value={date}
          max={today}
          onChange={(e) =>
            setParams(
              (prev) => {
                const next = new URLSearchParams(prev)
                if (e.target.value) next.set('date', e.target.value)
                else next.delete('date')
                return next
              },
              { replace: true },
            )
          }
          className="field text-[14px] font-normal"
        />
      </label>
    </div>
  )

  return (
    <ReportLayout
      type="net-worth"
      title="Patrimonio"
      scope={`Al ${formatFullDate(date)}`}
      controls={controls}
      csvParams={apiParams}
      generatedAt={data?.generated_at}
      baseCurrency={data?.base_currency}
    >
      {report.isLoading ? (
        <LoadingBlock label="Recupero delle quotazioni…" />
      ) : report.isError ? (
        <ErrorBlock>{apiErrorMessage(report.error, 'Report non disponibile. Riprova.')}</ErrorBlock>
      ) : data ? (
        <NetWorthBody report={data} />
      ) : null}
    </ReportLayout>
  )
}

function NetWorthBody({ report }: { report: NetWorthReport }) {
  const base = report.base_currency
  const otherLines = [
    { label: 'Spese anticipate per altri, da rientrare', value: toNumber(report.total_credits_value) },
    { label: 'Tasse P.IVA versate in anticipo', value: toNumber(report.total_tax_credit) },
    { label: 'Anticipi ricevuti per spese non ancora fatte', value: -toNumber(report.total_advances_value) },
    { label: 'Tasse P.IVA maturate e non ancora pagate', value: -toNumber(report.total_tax_debt) },
  ].filter((line) => line.value !== 0)

  return (
    <>
      <Card className="break-inside-avoid">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-5">
          <Figure label="Patrimonio netto" value={report.total_net_worth} currency={base} />
          <Figure label="Liquidità" value={report.total_cash_balance} currency={base} />
          <Figure label="Investimenti" value={report.total_holdings_value} currency={base} />
          <Figure label="Beni" value={report.total_physical_assets_value} currency={base} />
          <Figure
            label="Crediti e debiti"
            value={
              toNumber(report.total_credits_value) - toNumber(report.total_advances_value) - toNumber(report.total_tax_liability)
            }
            currency={base}
          />
        </dl>
        <p className="mt-3 text-[12px] text-ink-3">
          Quotazioni e cambi: l’ultima chiusura disponibile alla data. La liquidità somma i movimenti ai cambi registrati.
        </p>
      </Card>

      {report.has_unpriced && (
        <Notice>Alcune posizioni non hanno una quotazione a questa data: sono indicate come “non quotate” e non entrano nei totali.</Notice>
      )}

      <Card title="Conti" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
        <table className={`${tableClass} mt-2`}>
          <thead>
            <tr className={headRowClass}>
              <th className={thClass}>Conto</th>
              <th className={thClass}>Tipo</th>
              <th className={`${thClass} text-right`}>Saldo</th>
              <th className={`${thClass} text-right`}>In {base}</th>
            </tr>
          </thead>
          <tbody>
            {report.accounts.map((a) => (
              <tr key={a.account_id} className={rowClass}>
                <td className={tdClass}>
                  {a.account_name}
                  {a.closed_at && <span className="text-ink-3"> · chiuso il {formatFullDate(a.closed_at)}</span>}
                </td>
                <td className={`${tdClass} text-ink-2`}>{ACCOUNT_TYPE_LABELS[a.account_type] ?? a.account_type}</td>
                <td className={numClass}>
                  {formatAmount(a.balance, a.currency)} <span className="ccy">{a.currency}</span>
                </td>
                <td className={numClass}>{formatAmount(a.balance_base_currency, base)}</td>
              </tr>
            ))}
            {report.accounts.length === 0 && (
              <tr>
                <td colSpan={4} className={`${tdClass} text-ink-3`}>
                  Nessun conto con movimenti a questa data.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>

      {report.holdings.length > 0 && (
        <Card title="Investimenti" padded={false} className="overflow-x-auto print:overflow-visible">
          <table className={`${tableClass} mt-2`}>
            <thead>
              <tr className={headRowClass}>
                <th className={thClass}>Titolo</th>
                <th className={thClass}>Conto</th>
                <th className={`${thClass} text-right`}>Quantità</th>
                <th className={`${thClass} text-right`}>Prezzo</th>
                <th className={`${thClass} text-right`}>Valore {base}</th>
              </tr>
            </thead>
            <tbody>
              {report.holdings.map((h) => (
                <tr key={`${h.account_id}-${h.asset_id}`} className={rowClass}>
                  <td className={tdClass}>
                    <span className="font-bold">{h.symbol}</span> <span className="text-ink-2">{h.name}</span>
                  </td>
                  <td className={`${tdClass} text-ink-2`}>{h.account_name}</td>
                  <td className={numClass}>{formatQuantity(h.quantity)}</td>
                  <td className={numClass}>
                    {h.price !== null ? (
                      <>
                        {formatAmount(h.price, h.currency)} <span className="ccy">{h.currency}</span>
                      </>
                    ) : (
                      <span className="text-warn">non quotato</span>
                    )}
                  </td>
                  <td className={numClass}>{h.value_base_currency !== null ? formatAmount(h.value_base_currency, base) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {report.physical_assets.length > 0 && (
        <Card title="Beni" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
          <table className={`${tableClass} mt-2`}>
            <thead>
              <tr className={headRowClass}>
                <th className={thClass}>Bene</th>
                <th className={thClass}>Tipo</th>
                <th className={`${thClass} text-right`}>Valore {base}</th>
              </tr>
            </thead>
            <tbody>
              {report.physical_assets.map((p) => (
                <tr key={p.id} className={rowClass}>
                  <td className={tdClass}>{p.name}</td>
                  <td className={`${tdClass} text-ink-2`}>{p.kind === 'vehicle' ? 'Veicolo' : 'Metallo prezioso'}</td>
                  <td className={numClass}>
                    {p.value_base_currency !== null ? formatAmount(p.value_base_currency, base) : <span className="text-warn">non quotato</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {otherLines.length > 0 && (
        <Card title="Crediti e debiti" padded={false} className="break-inside-avoid overflow-x-auto print:overflow-visible">
          <table className={`${tableClass} mt-2`}>
            <tbody>
              {otherLines.map((line) => (
                <tr key={line.label} className={rowClass}>
                  <td className={tdClass}>{line.label}</td>
                  <td className={numClass}>{formatAmount(line.value, base)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  )
}
