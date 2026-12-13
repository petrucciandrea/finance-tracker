/**
 * Dialogs opened from a goal's row menu: its fixed monthly amount (pillar 4),
 * and the month's giroconti that count toward it — the way to count a PAC
 * paid by hand, so the plan doesn't offer the same money again.
 */
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { ErrorBlock, LoadingBlock } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { Tip } from '@/components/ui/Tip'
import { useGoalTransfers, useLinkAllocation, useUnlinkAllocation, useUpdateGoal } from '@/hooks/useSavingsGoals'
import { apiErrorMessage } from '@/lib/apiError'
import { formatAmount, formatMonthYear, formatShortDate } from '@/lib/format'
import type { GoalTransferRow, SavingsGoal } from '@/types'

function ContributionForm({ goal, onDone }: { goal: SavingsGoal; onDone: () => void }) {
  const updateGoal = useUpdateGoal()
  const [value, setValue] = useState(goal.monthly_contribution ? String(Number(goal.monthly_contribution)) : '')
  const [error, setError] = useState<string | null>(null)

  async function save(next: string | null) {
    setError(null)
    try {
      await updateGoal.mutateAsync({ id: goal.id, payload: { monthly_contribution: next } })
      onDone()
    } catch (e) {
      // 409 when removing it would make a second goal that takes the rest.
      setError(apiErrorMessage(e, 'Impossibile salvare il versamento.'))
    }
  }

  const typed = value.trim().replace(',', '.')
  const valid = typed !== '' && Number.isFinite(Number(typed)) && Number(typed) > 0
  return (
    <div className="flex flex-col gap-4">
      <Field label="Importo al mese" htmlFor="goal-contribution-edit" hint="Ogni mese l’obiettivo riceve questa cifra, dopo i pilastri 1–3.">
        <input id="goal-contribution-edit" inputMode="decimal" className="field" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Es. 200" />
      </Field>
      {error && <ErrorBlock>{error}</ErrorBlock>}
      <div className="flex flex-wrap justify-end gap-2">
        {goal.monthly_contribution && (
          <Button onClick={() => save(null)} disabled={updateGoal.isPending}>
            Togli il versamento
          </Button>
        )}
        <Button variant="primary" onClick={() => save(typed)} disabled={!valid || updateGoal.isPending}>
          {updateGoal.isPending ? 'Salvataggio…' : 'Salva'}
        </Button>
      </div>
    </div>
  )
}

export function ContributionDialog({ goal, onClose }: { goal: SavingsGoal | null; onClose: () => void }) {
  return (
    <Dialog
      open={!!goal}
      onClose={onClose}
      title={`Versamento mensile di “${goal?.name ?? ''}”`}
      description={
        <>
          Una cifra fissa al mese, come un PAC.{' '}
          <Tip>
            Senza versamento un obiettivo senza target riceve tutto ciò che avanza, e ce ne può essere uno solo. Con il versamento riceve solo la sua
            cifra, e il resto scende all’obiettivo successivo.
          </Tip>
        </>
      }
    >
      {goal && <ContributionForm key={goal.id} goal={goal} onDone={onClose} />}
    </Dialog>
  )
}

function TransferRow({ row, action }: { row: GoalTransferRow; action: ReactNode }) {
  return (
    <li className="flex items-center justify-between gap-3 border-t border-line py-2 first:border-t-0">
      <span className="min-w-0 text-[13px]">
        <b className="tabular-nums">
          {formatAmount(row.amount, row.currency)} {row.currency}
        </b>{' '}
        il {formatShortDate(row.date)}
        <span className="block truncate text-ink-3">
          {row.from_account_name ? `da ${row.from_account_name}` : ''}
          {row.description ? ` · ${row.description}` : ''}
        </span>
      </span>
      {action}
    </li>
  )
}

function GoalTransfers({ goal, date }: { goal: SavingsGoal; date: string }) {
  const { data, isLoading, isError } = useGoalTransfers(goal.id, date)
  const link = useLinkAllocation()
  const unlink = useUnlinkAllocation()
  const [error, setError] = useState<string | null>(null)

  async function run(promise: Promise<unknown>) {
    setError(null)
    try {
      await promise
    } catch (e) {
      setError(apiErrorMessage(e, 'Operazione non riuscita.'))
    }
  }

  if (isLoading) return <LoadingBlock className="h-24" />
  if (isError || !data) return <ErrorBlock>Non è stato possibile caricare i giroconti.</ErrorBlock>
  const busy = link.isPending || unlink.isPending
  return (
    <div className="flex flex-col gap-4">
      <section>
        <h3 className="text-[13px] font-extrabold text-ink-2">Contano per l’obiettivo</h3>
        {data.counted.length === 0 ? (
          <p className="text-[13px] text-ink-3">Ancora nessun giroconto in {formatMonthYear(data.period_start).toLowerCase()}.</p>
        ) : (
          <ul>
            {data.counted.map((row) => (
              <TransferRow
                key={row.transaction_id}
                row={row}
                action={
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() => run(unlink.mutateAsync({ goalId: goal.id, allocationId: row.allocation_id as string }))}
                  >
                    Scollega
                  </Button>
                }
              />
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3 className="text-[13px] font-extrabold text-ink-2">Fatti a mano verso i suoi conti</h3>
        {data.candidates.length === 0 ? (
          <p className="text-[13px] text-ink-3">Nessun altro giroconto verso i conti dell’obiettivo questo mese.</p>
        ) : (
          <ul>
            {data.candidates.map((row) => (
              <TransferRow
                key={row.transaction_id}
                row={row}
                action={
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={busy}
                    onClick={() => run(link.mutateAsync({ goalId: goal.id, transactionId: row.transaction_id }))}
                  >
                    Conta
                  </Button>
                }
              />
            ))}
          </ul>
        )}
      </section>
      {error && <ErrorBlock>{error}</ErrorBlock>}
    </div>
  )
}

export function GoalTransfersDialog({ goal, date, onClose }: { goal: SavingsGoal | null; date: string; onClose: () => void }) {
  return (
    <Dialog
      open={!!goal}
      onClose={onClose}
      size="md"
      title={`Giroconti del mese per “${goal?.name ?? ''}”`}
      description={
        <>
          Un giroconto che conta per l’obiettivo è risparmio del mese: il piano non lo propone di nuovo.{' '}
          <Tip>Scollegarlo non cancella il movimento, smette solo di contarlo. Per un giroconto nuovo puoi scegliere l’obiettivo già nel modulo.</Tip>
        </>
      }
    >
      {goal && <GoalTransfers goal={goal} date={date} />}
    </Dialog>
  )
}
