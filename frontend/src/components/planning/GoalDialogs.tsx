/**
 * Dialogs opened from a goal's row menu: a long-term goal's target and PAC
 * products (pillar 4), and the month's giroconti that count toward a goal —
 * the way to count money moved by hand, so the plan doesn't offer it again.
 */
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { ErrorBlock, LoadingBlock } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { CloseIcon } from '@/components/ui/Icon'
import { StatusChip } from '@/components/ui/StatusChip'
import { Tip } from '@/components/ui/Tip'
import { GoalSourcesForm } from '@/components/planning/GoalRows'
import { useAccounts } from '@/hooks/useAccounts'
import { useHoldings } from '@/hooks/usePortfolio'
import {
  useAddPacProduct,
  useGoalTransfers,
  useLinkAllocation,
  useRemoveGoalSource,
  useUnlinkAllocation,
  useUpdateGoal,
  useUpdatePacProduct,
} from '@/hooks/useSavingsGoals'
import { apiErrorMessage } from '@/lib/apiError'
import { formatAmount, formatMonthYear, formatShortDate, toISODate } from '@/lib/format'
import { sourceLabel } from '@/lib/goals'
import type { AssetType, GoalTransferRow, SavingsGoal, SavingsGoalSource, SavingsGoalSourceUpdatePayload, TargetMode } from '@/types'

const decimal = (v: string) => v.trim().replace(',', '.')
const isPositive = (v: string) => v !== '' && Number.isFinite(Number(v)) && Number(v) > 0
const isDay = (v: string) => /^\d{1,2}$/.test(v.trim()) && Number(v) >= 1 && Number(v) <= 31

/**
 * A long-term goal's target and whether it is a PAC. A PAC created with its
 * monthly amount typed as the target read as reached and stopped: the
 * target here is the total value to stop at, said so in the field.
 */
function TargetForm({ goal }: { goal: SavingsGoal }) {
  const updateGoal = useUpdateGoal()
  const [hasTarget, setHasTarget] = useState(goal.target_mode === 'fixed_amount')
  const [target, setTarget] = useState(goal.target_amount ? String(Number(goal.target_amount)) : '')
  const [pac, setPac] = useState(!!goal.pac)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const valid = !hasTarget || isPositive(decimal(target))

  async function save() {
    setError(null)
    setSaved(false)
    const target_mode: TargetMode = hasTarget ? 'fixed_amount' : 'open_ended'
    try {
      await updateGoal.mutateAsync({
        id: goal.id,
        payload: { target_mode, target_amount: hasTarget ? decimal(target) : null, target_months: null, pac },
      })
      setSaved(true)
    } catch (e) {
      // 409 when it would leave two goals that take the rest.
      setError(apiErrorMessage(e, 'Impossibile salvare.'))
    }
  }

  return (
    <section className="flex flex-col gap-2">
      <label className="flex items-center gap-2 text-[14px] font-semibold">
        <input type="checkbox" checked={pac} onChange={(e) => setPac(e.target.checked)} className="h-[18px] w-[18px] accent-accent" />
        Piano di accumulo (PAC)
        <Tip label="Cos’è un PAC qui">
          Ogni mese l’obiettivo chiede la somma dei suoi prodotti, dopo tasse, fondo emergenza e accantonamenti, e lascia il resto agli obiettivi
          sotto. Senza PAC, un obiettivo senza target riceve tutto ciò che avanza, e ce ne può essere uno solo.
        </Tip>
      </label>
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-[13px] font-extrabold text-ink-2">Target</legend>
        <label className="flex items-center gap-2 text-[14px]">
          <input type="radio" name="goal-target" checked={!hasTarget} onChange={() => setHasTarget(false)} className="accent-accent" />
          {pac ? 'Senza target: il PAC continua' : 'Senza target: riceve ciò che avanza'}
        </label>
        <label className="flex items-center gap-2 text-[14px]">
          <input type="radio" name="goal-target" checked={hasTarget} onChange={() => setHasTarget(true)} className="accent-accent" />
          Fermati a un valore totale
        </label>
        {hasTarget && (
          <Field label="Valore totale da raggiungere" htmlFor="goal-target-edit" hint="Quanto deve valere l’obiettivo, non la rata del mese.">
            <input id="goal-target-edit" inputMode="decimal" className="field" value={target} onChange={(e) => setTarget(e.target.value)} />
          </Field>
        )}
      </fieldset>
      {error && <ErrorBlock>{error}</ErrorBlock>}
      <div className="flex items-center justify-end gap-3">
        {saved && <span className="text-[13px] text-pos">Salvato</span>}
        <Button variant="primary" onClick={save} disabled={!valid || updateGoal.isPending}>
          {updateGoal.isPending ? 'Salvataggio…' : 'Salva'}
        </Button>
      </div>
    </section>
  )
}

function ProductRow({ goal, source }: { goal: SavingsGoal; source: SavingsGoalSource }) {
  const { data: accounts } = useAccounts()
  const update = useUpdatePacProduct()
  const remove = useRemoveGoalSource()
  const [amount, setAmount] = useState(source.monthly_amount ? String(Number(source.monthly_amount)) : '')
  const [day, setDay] = useState(source.purchase_day ? String(source.purchase_day) : '')
  const [error, setError] = useState<string | null>(null)
  const [pausing, setPausing] = useState(false)
  const [resumeOn, setResumeOn] = useState('')
  const changed = decimal(amount) !== String(Number(source.monthly_amount ?? 0)) || day.trim() !== String(source.purchase_day ?? '')
  const valid = isPositive(decimal(amount)) && isDay(day)
  const today = toISODate(new Date())
  // On pause now: started, and not yet over (resume_on is excluded).
  const paused = !!source.paused_since && source.paused_since <= today && (!source.resume_on || source.resume_on > today)

  function patch(payload: SavingsGoalSourceUpdatePayload) {
    return run(update.mutateAsync({ goalId: goal.id, sourceId: source.id, payload }))
  }

  async function run(promise: Promise<unknown>): Promise<boolean> {
    setError(null)
    try {
      await promise
      return true
    } catch (e) {
      setError(apiErrorMessage(e, 'Operazione non riuscita.'))
      return false
    }
  }

  return (
    <li className="border-t border-line py-2 first:border-t-0">
      <div className="grid grid-cols-[1fr_6.5rem_4rem_auto] items-end gap-2">
        <span className="min-w-0 truncate pb-2 text-[14px] font-semibold">{sourceLabel(source, accounts)}</span>
        <label className="flex flex-col gap-0.5 text-[12px] text-ink-2">
          Al mese
          <input inputMode="decimal" className="field h-9 py-0 tabular-nums" value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
        <label className="flex flex-col gap-0.5 text-[12px] text-ink-2">
          Giorno
          <input inputMode="numeric" className="field h-9 py-0 tabular-nums" value={day} onChange={(e) => setDay(e.target.value)} />
        </label>
        <span className="flex gap-1">
          {changed && (
            <Button onClick={() => patch({ monthly_amount: decimal(amount), purchase_day: Number(day) })} disabled={!valid || update.isPending}>
              Salva
            </Button>
          )}
          {paused ? (
            <Button onClick={() => patch({ resume_on: today })} disabled={update.isPending}>
              Riprendi
            </Button>
          ) : (
            !pausing && <Button onClick={() => setPausing(true)}>Pausa</Button>
          )}
          <button
            type="button"
            onClick={() => run(remove.mutateAsync({ goalId: goal.id, sourceId: source.id }))}
            disabled={remove.isPending}
            aria-label={`Togli ${source.asset?.symbol ?? 'il prodotto'} dal PAC`}
            className="grid h-9 w-9 cursor-pointer place-items-center rounded-[10px] text-ink-2 hover:bg-card-2"
          >
            <CloseIcon />
          </button>
        </span>
      </div>
      {paused && (
        <p className="mt-1 text-[13px] text-ink-2">
          <StatusChip>In pausa</StatusChip> dal {formatShortDate(source.paused_since!)}
          {source.resume_on ? `, riprende il ${formatShortDate(source.resume_on)}` : ', finché non lo riprendi'}. Non entra nel versamento e non dà
          avvisi.
        </p>
      )}
      {pausing && !paused && (
        <div className="mt-2 flex flex-wrap items-end gap-2 rounded-[10px] bg-card-2 p-2">
          <label className="flex flex-col gap-0.5 text-[12px] text-ink-2">
            Riprende il (facoltativo)
            <input type="date" className="field h-9 py-0" min={today} value={resumeOn} onChange={(e) => setResumeOn(e.target.value)} />
          </label>
          <Button
            variant="primary"
            onClick={async () => {
              if (await patch({ paused_since: today, resume_on: resumeOn || null })) setPausing(false)
            }}
            disabled={update.isPending || (!!resumeOn && resumeOn <= today)}
          >
            Metti in pausa
          </Button>
          <Button onClick={() => setPausing(false)}>Annulla</Button>
          <p className="w-full text-[12px] text-ink-3">
            Utile per un ribilanciamento: il versamento del PAC scende della sua quota. Se vuoi tenere lo stesso totale, alza l’importo di un altro
            prodotto.
          </p>
        </div>
      )}
      {error && <p className="mt-1 text-[13px] text-neg">{error}</p>}
    </li>
  )
}

const OTHER = '__other__'

function AddProductForm({ goal }: { goal: SavingsGoal }) {
  const { data: accounts } = useAccounts()
  // Only mounted while the dialog is open: listing holdings prices them live.
  const { data: holdings } = useHoldings()
  const add = useAddPacProduct()
  const update = useUpdatePacProduct()
  const brokers = (accounts ?? []).filter((a) => !a.closed_at && (a.type === 'investment' || a.type === 'crypto_wallet'))
  const [accountId, setAccountId] = useState('')
  const [product, setProduct] = useState('')
  const [symbol, setSymbol] = useState('')
  const [assetType, setAssetType] = useState<AssetType>('etf')
  const [amount, setAmount] = useState('')
  const [day, setDay] = useState('')
  const [error, setError] = useState<string | null>(null)

  const account = brokers.find((a) => a.id === accountId)
  const planned = new Set(goal.sources.filter((s) => s.monthly_amount).map((s) => s.asset_id))
  const held = (holdings ?? []).filter((h) => h.account_id === accountId && !planned.has(h.asset.id))
  const other = product === OTHER
  const valid = !!account && (other ? symbol.trim() !== '' : product !== '') && isPositive(decimal(amount)) && isDay(day)

  async function submit() {
    setError(null)
    const plan = { monthly_amount: decimal(amount), purchase_day: Number(day) }
    // A holding already linked to this goal becomes a product in place.
    const linked = goal.sources.find((s) => s.account_id === accountId && s.asset_id === product)
    try {
      if (linked) await update.mutateAsync({ goalId: goal.id, sourceId: linked.id, payload: plan })
      else
        await add.mutateAsync({
          goalId: goal.id,
          payload: other
            ? { account_id: accountId, symbol: symbol.trim().toUpperCase(), asset_type: assetType, ...plan }
            : { account_id: accountId, asset_id: product, ...plan },
        })
      setProduct('')
      setSymbol('')
      setAmount('')
      setDay('')
    } catch (e) {
      // 409 when the product already funds another goal; 422 for an unknown symbol.
      setError(apiErrorMessage(e, 'Impossibile aggiungere il prodotto.'))
    }
  }

  if (brokers.length === 0) {
    return <p className="text-[13px] text-ink-3">Serve un conto di tipo investimento o crypto wallet: crealo da Conti.</p>
  }
  return (
    <div className="flex flex-col gap-3 rounded-[10px] border border-dashed border-field p-3">
      <h3 className="text-[13px] font-extrabold text-ink-2">Aggiungi un prodotto</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Conto" htmlFor="pac-account">
          <select
            id="pac-account"
            className="field"
            value={accountId}
            onChange={(e) => {
              setAccountId(e.target.value)
              setProduct('')
            }}
          >
            <option value="">Scegli…</option>
            {brokers.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Prodotto" htmlFor="pac-product">
          <select id="pac-product" className="field" value={product} onChange={(e) => setProduct(e.target.value)} disabled={!account}>
            <option value="">Scegli…</option>
            {held.map((h) => (
              <option key={h.asset.id} value={h.asset.id}>
                {h.asset.symbol} · {h.asset.name}
              </option>
            ))}
            <option value={OTHER}>Non ancora in portafoglio…</option>
          </select>
        </Field>
        {other && (
          <>
            <Field label="Simbolo" htmlFor="pac-symbol" hint="Come su Yahoo Finance, es. VWCE.DE, CSPX.L; per le crypto BTC.">
              <input id="pac-symbol" className="field" value={symbol} onChange={(e) => setSymbol(e.target.value)} />
            </Field>
            <Field label="Tipo" htmlFor="pac-type">
              <select id="pac-type" className="field" value={assetType} onChange={(e) => setAssetType(e.target.value as AssetType)}>
                <option value="etf">ETF</option>
                <option value="stock">Azione</option>
                <option value="crypto">Crypto</option>
              </select>
            </Field>
          </>
        )}
        <Field label="Importo al mese" htmlFor="pac-amount">
          <input id="pac-amount" inputMode="decimal" className="field" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="Es. 100" />
        </Field>
        <Field label="Giorno dell’acquisto" htmlFor="pac-day" hint="1–31. Se cade di sabato o festivo vale il giorno lavorativo dopo.">
          <input id="pac-day" inputMode="numeric" className="field" value={day} onChange={(e) => setDay(e.target.value)} placeholder="Es. 5" />
        </Field>
      </div>
      {error && <ErrorBlock>{error}</ErrorBlock>}
      <div className="flex justify-end">
        <Button variant="primary" onClick={submit} disabled={!valid || add.isPending || update.isPending}>
          {add.isPending || update.isPending ? 'Aggiunta…' : 'Aggiungi'}
        </Button>
      </div>
    </div>
  )
}

function PacProducts({ goal, currency }: { goal: SavingsGoal; currency: string }) {
  const products = goal.sources.filter((s) => s.monthly_amount)
  const today = toISODate(new Date())
  const pausedCount = products.filter((s) => s.paused_since && s.paused_since <= today && (!s.resume_on || s.resume_on > today)).length
  return (
    <section className="flex flex-col gap-3 border-t border-line pt-4">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-[14px] font-extrabold">Prodotti</h3>
        <span className="text-[13px] text-ink-2 tabular-nums">
          Versamento mensile: <b className="text-ink">
            {formatAmount(goal.monthly_contribution ?? '0', currency)} {currency}
          </b>
          {pausedCount > 0 && ` (${pausedCount} in pausa)`}
        </span>
      </div>
      {products.length === 0 ? (
        <p className="text-[13px] text-ink-3">Nessun prodotto: il PAC non chiede ancora niente.</p>
      ) : (
        <ul>
          {products.map((s) => (
            <ProductRow key={`${s.id}:${s.monthly_amount}:${s.purchase_day}`} goal={goal} source={s} />
          ))}
        </ul>
      )}
      <AddProductForm goal={goal} />
    </section>
  )
}

export function PacDialog({ goal, currency, onClose }: { goal: SavingsGoal | null; currency: string; onClose: () => void }) {
  return (
    <Dialog
      open={!!goal}
      onClose={onClose}
      size="md"
      title={goal?.pac ? `Piano di accumulo “${goal?.name ?? ''}”` : `Target di “${goal?.name ?? ''}”`}
      description={goal?.pac ? 'Il versamento mensile è la somma dei prodotti.' : undefined}
    >
      {goal && (
        <div className="flex flex-col gap-4">
          <TargetForm key={`${goal.id}:${goal.pac}`} goal={goal} />
          {goal.pac && <PacProducts goal={goal} currency={currency} />}
          {goal.pac && (
            <section className="flex flex-col gap-2 border-t border-line pt-4">
              <h3 className="text-[14px] font-extrabold">
                Altre fonti{' '}
                <Tip label="Cosa sono le altre fonti">
                  Il conto dove arrivano i giroconti e i titoli che contano nel valore del PAC senza un acquisto mensile, per esempio un ETF che non compri
                  più.
                </Tip>
              </h3>
              <GoalSourcesForm goal={goal} hide={(s) => !!s.monthly_amount} />
            </section>
          )}
        </div>
      )}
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
