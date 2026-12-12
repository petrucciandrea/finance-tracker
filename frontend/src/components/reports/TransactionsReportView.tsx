import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ReportLayout } from '@/components/reports/ReportLayout'
import { Figure } from '@/components/reports/parts'
import { CategorySelect } from '@/components/transactions/CategorySelect'
import { Amount } from '@/components/ui/Amount'
import { Card } from '@/components/ui/Card'
import { EmptyState, ErrorBlock, LoadingBlock } from '@/components/ui/EmptyState'
import { useAccounts } from '@/hooks/useAccounts'
import { useCategories } from '@/hooks/useCategories'
import { useTransactionsReport } from '@/hooks/useReports'
import { apiErrorMessage } from '@/lib/apiError'
import { endOfMonth, startOfMonth } from '@/lib/dates'
import { formatAmount, formatFullDate, formatNumericDate, toISODate } from '@/lib/format'
import { CREDIT_LABELS } from '@/lib/transactionFilters'
import { amountKind } from '@/lib/transactions'
import type { TransactionKind, TransactionsReport, TransactionsReportParams, TransactionsReportRow, TransactionType } from '@/types'

// One control for type and kind, as the list's two are exclusive anyway.
// "Entrate" is kind=income: money that counts as income, not every income row.
const FILTER_LABELS: Record<string, string> = {
  expense: 'Uscite',
  income: 'Entrate',
  transfer: 'Giroconti',
  ...CREDIT_LABELS,
}

function filterParams(filter: string): Pick<TransactionsReportParams, 'type' | 'kind'> {
  if (filter === 'expense' || filter === 'transfer') return { type: filter as TransactionType }
  if (filter === 'income' || filter in CREDIT_LABELS) return { kind: filter as TransactionKind }
  return {}
}

const fieldLabel = 'flex min-w-0 flex-col gap-1 text-[12px] font-bold text-ink-3'

function rowNotes(row: TransactionsReportRow): string[] {
  const notes: string[] = []
  if (row.counterpart_account_name) {
    notes.push(`Giroconto ${Number(row.amount) < 0 ? 'verso' : 'da'} ${row.counterpart_account_name}`)
  }
  if (row.lent_amount) {
    notes.push(
      `Anticipati per altri ${formatAmount(row.lent_amount, row.currency)}, rientrati ${formatAmount(row.repaid_amount ?? 0, row.currency)}`,
    )
  }
  if (row.repays_total) notes.push(`Rimborso di crediti per ${formatAmount(row.repays_total, row.currency)}`)
  if (row.repayment_excess && Number(row.repayment_excess) > 0) {
    notes.push(`di cui ${formatAmount(row.repayment_excess, row.currency)} in eccedenza (entrata)`)
  }
  if (row.awaiting_credit) notes.push('Anticipo ricevuto, in attesa della spesa')
  if (row.is_refund) notes.push('Reso')
  return notes
}

function scopeText(report: TransactionsReport | undefined, from: string, to: string, filter: string): string {
  const parts = [`${from ? formatFullDate(from) : 'Dall’inizio'} – ${to ? formatFullDate(to) : 'oggi'}`]
  if (report?.account_name) parts.push(report.account_name)
  if (report?.category_name) parts.push(report.category_name)
  if (filter) parts.push(FILTER_LABELS[filter])
  return parts.join(' · ')
}

export function TransactionsReportView() {
  const [today] = useState(() => new Date())
  const [params, setParams] = useSearchParams()
  const from = params.get('from') ?? toISODate(startOfMonth(today))
  const to = params.get('to') ?? toISODate(endOfMonth(today))
  const account = params.get('account') ?? ''
  const category = params.get('category') ?? ''
  const filter = (params.get('filter') ?? '') in FILTER_LABELS ? (params.get('filter') ?? '') : ''

  const { data: accounts } = useAccounts()
  const { data: categories } = useCategories()

  const apiParams: TransactionsReportParams = {
    date_from: from || undefined,
    date_to: to || undefined,
    account_id: account || undefined,
    category_id: category || undefined,
    ...filterParams(filter),
  }
  const report = useTransactionsReport(apiParams)

  function update(key: string, value: string) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        // An empty date stays in the URL: it means "unbounded", not "this month".
        if (value || key === 'from' || key === 'to') next.set(key, value)
        else next.delete(key)
        return next
      },
      { replace: true },
    )
  }

  const data = report.data
  const statement = !!data?.rows.some((r) => r.running_balance !== null)
  const accountCurrency = data?.account_currency ?? ''
  const base = data?.base_currency ?? ''

  const controls = (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
      <label className={fieldLabel}>
        Dal
        <input type="date" value={from} onChange={(e) => update('from', e.target.value)} className="field text-[14px] font-normal" />
      </label>
      <label className={fieldLabel}>
        Al
        <input type="date" value={to} onChange={(e) => update('to', e.target.value)} className="field text-[14px] font-normal" />
      </label>
      <label className={fieldLabel}>
        Conto
        <select value={account} onChange={(e) => update('account', e.target.value)} className="field text-[14px] font-normal">
          <option value="">Tutti i conti</option>
          {accounts?.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </label>
      <label className={fieldLabel}>
        Categoria
        <CategorySelect
          categories={categories}
          emptyLabel="Tutte le categorie"
          value={category}
          onChange={(e) => update('category', e.target.value)}
          className="field text-[14px] font-normal"
        />
      </label>
      <label className={fieldLabel}>
        Tipo
        <select value={filter} onChange={(e) => update('filter', e.target.value)} className="field text-[14px] font-normal">
          <option value="">Tutti i movimenti</option>
          {Object.entries(FILTER_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
    </div>
  )

  return (
    <ReportLayout
      type="transactions"
      title="Movimenti"
      scope={scopeText(data, from, to, filter)}
      controls={controls}
      csvParams={apiParams}
      generatedAt={data?.generated_at}
      baseCurrency={base}
    >
      {report.isLoading ? (
        <LoadingBlock />
      ) : report.isError ? (
        <ErrorBlock>
          {apiErrorMessage(report.error, 'Report non disponibile. Riprova.', {
            422: 'Troppi movimenti per un solo report: restringi il periodo o i filtri.',
          })}
        </ErrorBlock>
      ) : data ? (
        <>
          <Card className="break-inside-avoid">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
              {data.opening_balance !== null ? (
                <Figure label="Saldo iniziale" value={data.opening_balance} currency={accountCurrency} />
              ) : (
                <Figure label="Movimenti" text={String(data.rows.length)} />
              )}
              <Figure label="Entrate di cassa" value={data.total_in_base_currency} currency={base} />
              <Figure label="Uscite di cassa" value={data.total_out_base_currency} currency={base} />
              {data.closing_balance !== null ? (
                <Figure label="Saldo finale" value={data.closing_balance} currency={accountCurrency} />
              ) : (
                <Figure
                  label="Netto"
                  value={String(Number(data.total_in_base_currency) + Number(data.total_out_base_currency))}
                  currency={base}
                />
              )}
            </dl>
            {data.closing_balance !== null && !statement && data.rows.length > 0 && (
              <p className="mt-3 text-[12px] text-ink-3">
                Saldi del conto su tutti i suoi movimenti; l’elenco sotto mostra solo quelli filtrati.
              </p>
            )}
          </Card>

          {data.rows.length === 0 ? (
            <EmptyState title="Nessun movimento">Nessun movimento corrisponde a questi filtri.</EmptyState>
          ) : (
            <Card padded={false} className="overflow-x-auto print:overflow-visible">
              <table className="w-full border-collapse text-[13px] print:text-[10.5px]">
                <thead>
                  <tr className="border-b border-line text-left text-[12px] text-ink-3 print:text-[10px]">
                    <th className="px-3 py-2.5 font-bold">Data</th>
                    {!data.account_id && <th className="px-3 py-2.5 font-bold">Conto</th>}
                    <th className="px-3 py-2.5 font-bold">Categoria</th>
                    <th className="px-3 py-2.5 font-bold">Descrizione</th>
                    <th className="px-3 py-2.5 text-right font-bold">Importo</th>
                    {statement && <th className="px-3 py-2.5 text-right font-bold">Saldo</th>}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => {
                    const notes = rowNotes(row)
                    return (
                      <tr key={row.id} className="break-inside-avoid border-b border-line last:border-b-0 align-top">
                        <td className="px-3 py-2 whitespace-nowrap tabular-nums">{formatNumericDate(row.date)}</td>
                        {!data.account_id && (
                          <td className="px-3 py-2">
                            {row.account_name}
                            {row.account_deleted && <span className="text-ink-3"> (eliminato)</span>}
                          </td>
                        )}
                        <td className="px-3 py-2">{row.category_name ?? <span className="text-ink-3">—</span>}</td>
                        <td className="px-3 py-2">
                          {row.description ?? <span className="text-ink-3">—</span>}
                          {notes.length > 0 && <span className="block text-[12px] text-ink-3 print:text-[9.5px]">{notes.join(' · ')}</span>}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <Amount
                            value={row.amount}
                            currency={row.currency}
                            baseValue={row.amount_base_currency}
                            baseCurrency={base}
                            kind={amountKind(row)}
                            className="font-bold"
                          />
                        </td>
                        {statement && (
                          <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                            {formatAmount(row.running_balance, accountCurrency)}
                          </td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </Card>
          )}
        </>
      ) : null}
    </ReportLayout>
  )
}
