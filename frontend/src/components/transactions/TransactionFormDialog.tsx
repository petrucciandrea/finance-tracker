import { useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { CategorySelect } from '@/components/transactions/CategorySelect'
import { CommitmentWarning } from '@/components/transactions/CommitmentWarning'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { ErrorBlock } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { useAccounts } from '@/hooks/useAccounts'
import { useCategories } from '@/hooks/useCategories'
import { useSavingsGoals } from '@/hooks/useSavingsGoals'
import { useAdvances, useAllTransactions, useCreateTransaction, useCreateTransfer, useOpenCredits, useUpdateTransaction } from '@/hooks/useTransactions'
import { apiErrorMessage } from '@/lib/apiError'
import { NECESSITY_LABELS } from '@/lib/categories'
import { formatAmount, toISODate, toNumber } from '@/lib/format'
import { isAdvance, repaysOf } from '@/lib/transactions'
import type { NecessityLevel, Transaction, TransactionType } from '@/types'

const TYPE_OPTIONS: { value: TransactionType; label: string }[] = [
  { value: 'expense', label: 'Uscita' },
  { value: 'income', label: 'Entrata' },
  { value: 'transfer', label: 'Trasferimento' },
]

const baseSchema = z.object({
  type: z.enum(['expense', 'income', 'transfer']),
  account_id: z.string().min(1, 'Seleziona un conto'),
  // New transfers only: the giroconto's other side. An existing leg can't
  // change accounts, so edit mode never asks for it.
  to_account_id: z.string().optional(),
  // New transfers only: counted as that goal's saving for the month (a PAC
  // paid by hand), so the plan doesn't offer the same money again.
  goal_id: z.string().optional(),
  category_id: z.string().optional(),
  amount: z
    .string()
    .min(1, 'Importo obbligatorio')
    .refine((v) => Number.isFinite(Number(v.replace(',', '.'))) && Number(v.replace(',', '.')) > 0, 'Inserisci un importo maggiore di zero'),
  currency: z.string().length(3, 'Codice valuta di 3 lettere'),
  date: z.string().min(1, 'Data obbligatoria'),
  description: z.string().optional(),
  // Expense only — the backend 422s an override on income/transfer, since a
  // necessity level has no meaning there.
  necessity_level_override: z.enum(['primary', 'useful', 'discretionary']).or(z.literal('')).optional(),
  // Expense only: part of it paid on behalf of others. The spend counts only
  // the rest; what comes back later is a credit, not income.
  lent_enabled: z.boolean().optional(),
  lent_amount: z.string().optional(),
  // What a positive movement is: a plain income, a friend paying back money
  // fronted for them, money handed over ahead of such a spend, or a return on
  // one of the user's own expenses.
  income_kind: z.enum(['plain', 'repayment', 'advance', 'refund']).optional(),
  // Repayment under the credits: write the rest off as the user's own spend.
  // (Which credits it closes lives in component state: a list, not a field.)
  close_shortfall: z.boolean().optional(),
  shortfall_category_id: z.string().optional(),
  // Return: the expense it gives part of back.
  refunds_transaction_id: z.string().optional(),
  refund_search: z.string().optional(),
})

type IncomeKind = 'plain' | 'repayment' | 'advance' | 'refund'

const INCOME_KIND_OPTIONS: { value: IncomeKind; label: string }[] = [
  { value: 'plain', label: 'Entrata' },
  { value: 'repayment', label: 'Rimborso' },
  { value: 'advance', label: 'Anticipo' },
  { value: 'refund', label: 'Reso' },
]

const INCOME_KIND_HINTS: Record<IncomeKind, string> = {
  plain: 'Conta come entrata.',
  repayment: 'Ti restituiscono soldi che hai anticipato per loro: chiude il credito, non è un’entrata.',
  advance: 'Ti danno i soldi per una spesa che farai per loro: non è un’entrata, resta un debito verso di loro finché non registri la spesa e lo colleghi.',
  refund: 'Ti tornano soldi di una tua spesa (un reso): abbassa la spesa, non è un’entrata.',
}

// Two decimals: what a form compares is what a person typed.
function round2(value: number): number {
  return Math.round(value * 100) / 100
}

// One open credit a repayment can close. `room` is what it can still take:
// what is open, plus what the row being edited already closes on it.
interface CreditRow {
  id: string
  label: string
  date: string
  room: number
  currency: string
}

// Fill the credits oldest first: the usual reading of "here's 100 for the
// last few dinners". A credit the amount doesn't reach gets 0 and stays open.
function distribute(amount: number, rows: CreditRow[]): Record<string, number> {
  const out: Record<string, number> = {}
  let left = Number.isFinite(amount) && amount > 0 ? amount : 0
  for (const row of [...rows].sort((a, b) => a.date.localeCompare(b.date))) {
    const value = round2(Math.max(0, Math.min(row.room, left)))
    out[row.id] = value
    left = round2(left - value)
  }
  return out
}

function linksKey(links: { expense_id: string; amount: number }[]): string {
  return links
    .map((l) => `${l.expense_id}:${round2(l.amount)}`)
    .sort()
    .join('|')
}

function yearAgo(): string {
  const d = new Date()
  d.setFullYear(d.getFullYear() - 1)
  return toISODate(d)
}

type FormValues = z.infer<typeof baseSchema>

function parseAmount(value: string | undefined): number {
  return Number((value ?? '').replace(',', '.'))
}

function makeSchema(editing: boolean) {
  return baseSchema.superRefine((values, ctx) => {
    if (values.income_kind === 'refund' && !values.refunds_transaction_id) {
      ctx.addIssue({ code: 'custom', path: ['refunds_transaction_id'], message: 'Scegli la spesa a cui si riferisce il reso' })
    }
    if (values.type === 'expense' && values.lent_enabled && values.income_kind !== 'refund') {
      const lent = parseAmount(values.lent_amount)
      if (!Number.isFinite(lent) || lent <= 0) {
        ctx.addIssue({ code: 'custom', path: ['lent_amount'], message: 'Inserisci quanto hai anticipato per altri' })
      } else if (lent > parseAmount(values.amount)) {
        ctx.addIssue({ code: 'custom', path: ['lent_amount'], message: 'Non può superare l’importo della spesa' })
      }
    }
    if (editing || values.type !== 'transfer') return
    if (!values.to_account_id) {
      ctx.addIssue({ code: 'custom', path: ['to_account_id'], message: 'Seleziona il conto di destinazione' })
    } else if (values.to_account_id === values.account_id) {
      ctx.addIssue({ code: 'custom', path: ['to_account_id'], message: 'Scegli un conto diverso da quello di partenza' })
    }
  })
}

interface Props {
  open: boolean
  onClose: () => void
  // Edit mode when given. Account, type and currency are fixed after
  // creation (the backend's update schema doesn't accept them).
  transaction?: Transaction | null
}

function initialValues(transaction?: Transaction | null): FormValues {
  if (transaction) {
    return {
      type: transaction.type,
      account_id: transaction.account_id,
      to_account_id: '',
      goal_id: '',
      category_id: transaction.category_id ?? '',
      amount: String(Math.abs(Number(transaction.amount))),
      currency: transaction.currency,
      date: transaction.date,
      description: transaction.description ?? '',
      necessity_level_override: transaction.necessity_level_override ?? '',
      lent_enabled: transaction.lent_amount !== null,
      lent_amount: transaction.lent_amount !== null ? String(Number(transaction.lent_amount)) : '',
      income_kind: transaction.refunds_transaction_id
        ? 'refund'
        : repaysOf(transaction).length > 0
          ? 'repayment'
          : isAdvance(transaction)
            ? 'advance'
            : 'plain',
      close_shortfall: false,
      shortfall_category_id: '',
      refunds_transaction_id: transaction.refunds_transaction_id ?? '',
      refund_search: '',
    }
  }
  return {
    type: 'expense',
    account_id: '',
    to_account_id: '',
    goal_id: '',
    category_id: '',
    amount: '',
    currency: '',
    date: toISODate(new Date()),
    description: '',
    necessity_level_override: '',
    lent_enabled: false,
    lent_amount: '',
    income_kind: 'plain',
    close_shortfall: false,
    shortfall_category_id: '',
    refunds_transaction_id: '',
    refund_search: '',
  }
}

function TransactionForm({ transaction, onDone }: { transaction?: Transaction | null; onDone: () => void }) {
  const editing = !!transaction
  const { data: accounts } = useAccounts()
  const { data: categories } = useCategories()
  const createTransaction = useCreateTransaction()
  const createTransfer = useCreateTransfer()
  const updateTransaction = useUpdateTransaction()
  const [serverError, setServerError] = useState<string | null>(null)

  const {
    register,
    handleSubmit,
    control,
    setValue,
    getValues,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({ resolver: zodResolver(makeSchema(editing)), defaultValues: initialValues(transaction) })

  const type = useWatch({ control, name: 'type' })
  const fromAccountId = useWatch({ control, name: 'account_id' })
  const toAccountId = useWatch({ control, name: 'to_account_id' })
  const lentEnabled = useWatch({ control, name: 'lent_enabled' })
  const lentAmount = useWatch({ control, name: 'lent_amount' })
  const amountValue = useWatch({ control, name: 'amount' })
  const currencyValue = useWatch({ control, name: 'currency' })
  const incomeKind = useWatch({ control, name: 'income_kind' }) ?? 'plain'
  const refundsId = useWatch({ control, name: 'refunds_transaction_id' })
  const refundSearch = useWatch({ control, name: 'refund_search' }) ?? ''
  const closeShortfall = useWatch({ control, name: 'close_shortfall' })
  // A positive movement can be an income, a repayment or a return. A return is
  // stored as an expense (still positive), so an existing one is edited here too.
  const isRefundRow = !!transaction?.refunds_transaction_id
  const canChooseKind = editing ? transaction.type === 'income' || isRefundRow : type === 'income'
  // A return is the user's own money back: it can't become money of others.
  const kindOptions = isRefundRow ? INCOME_KIND_OPTIONS.filter((o) => o.value !== 'repayment' && o.value !== 'advance') : INCOME_KIND_OPTIONS
  const isRefund = canChooseKind && incomeKind === 'refund'
  // What the row will be once saved: the type control for everything else.
  const effectiveType: TransactionType = canChooseKind ? (isRefund ? 'expense' : 'income') : type
  const { data: openCredits } = useOpenCredits(type === 'income')

  // Repayment: which credits it closes, and how much goes to each. The amounts
  // follow the movement's amount (oldest credit first) until the user edits
  // one; `manual` then holds what they typed. An existing split of several
  // credits starts manual, so opening the form doesn't reshuffle it.
  const ownLinks = new Map((transaction ? repaysOf(transaction) : []).map((l) => [l.expense_id, toNumber(l.amount)]))
  const [selected, setSelected] = useState<string[]>(() => (transaction ? repaysOf(transaction) : []).map((l) => l.expense_id))
  const [manual, setManual] = useState<Record<string, string> | null>(() =>
    transaction && repaysOf(transaction).length > 1 ? Object.fromEntries(repaysOf(transaction).map((l) => [l.expense_id, String(toNumber(l.amount))])) : null,
  )
  // A new movement's amount is filled in from the credits picked until the
  // user types one.
  const [amountAuto, setAmountAuto] = useState(!editing)
  const allCreditRows: CreditRow[] = (openCredits ?? []).map((t) => ({
    id: t.id,
    label: t.description || 'Spesa',
    date: t.date,
    room: round2(toNumber(t.lent_amount) - toNumber(t.repaid_amount) + (ownLinks.get(t.id) ?? 0)),
    currency: t.currency,
  }))
  // A credit this row closes in full is no longer "open", so it isn't listed.
  for (const [id, amount] of ownLinks) {
    if (!allCreditRows.some((r) => r.id === id)) {
      allCreditRows.push({ id, label: 'Spesa collegata', date: '', room: amount, currency: transaction?.currency ?? '' })
    }
  }
  const creditRows = allCreditRows.filter((r) => selected.includes(r.id) || !currencyValue || r.currency === currencyValue.toUpperCase())
  const selectedRows = allCreditRows.filter((r) => selected.includes(r.id))
  const typedAmount = parseAmount(amountValue)
  const isRepaymentKind = effectiveType === 'income' && incomeKind === 'repayment'
  const isAdvanceKind = effectiveType === 'income' && incomeKind === 'advance'
  const isRepayment = isRepaymentKind && selectedRows.length > 0
  const autoSplit = distribute(typedAmount, selectedRows)
  const linkAmounts: Record<string, number> = manual
    ? Object.fromEntries(selectedRows.map((r) => [r.id, round2(parseAmount(manual[r.id]) || 0)]))
    : autoSplit
  const linked = selectedRows.filter((r) => linkAmounts[r.id] > 0)
  const totalLinked = round2(linked.reduce((sum, r) => sum + linkAmounts[r.id], 0))
  const validAmount = Number.isFinite(typedAmount) && typedAmount > 0
  // Above the credits is an excess (income), accepted only when each closes
  // exactly; below them the rest can be written off.
  const excess = isRepayment && validAmount && typedAmount > totalLinked ? round2(typedAmount - totalLinked) : null
  const shortfall = isRepayment ? round2(linked.reduce((sum, r) => sum + Math.max(0, r.room - linkAmounts[r.id]), 0)) : 0
  let creditProblem: string | null = null
  if (isRepaymentKind && selectedRows.length === 0) creditProblem = 'Scegli almeno un credito'
  else if (isRepayment && validAmount) {
    const over = selectedRows.find((r) => linkAmounts[r.id] > r.room)
    if (over) creditProblem = `«${over.label}» ha solo ${formatAmount(over.room, over.currency)} da incassare`
    else if (linked.length === 0) creditProblem = 'Dai un importo ad almeno un credito'
    else if (totalLinked > typedAmount) creditProblem = `I crediti sommano ${formatAmount(totalLinked, currencyValue || undefined)}: più dell’importo`
    else if (excess !== null && shortfall > 0) creditProblem = 'C’è un’eccedenza ma non tutti i crediti si chiudono: chiudili per intero prima'
  }
  const [showCreditProblem, setShowCreditProblem] = useState(false)

  function toggleCredit(row: CreditRow) {
    const adding = !selected.includes(row.id)
    const next = adding ? [...selected, row.id] : selected.filter((id) => id !== row.id)
    setSelected(next)
    // Same currency as the spend (the backend 422s otherwise).
    if (adding) setValue('currency', row.currency)
    if (manual) {
      setManual(adding ? { ...manual, [row.id]: String(row.room) } : Object.fromEntries(Object.entries(manual).filter(([id]) => id !== row.id)))
    }
    // The usual case is "all of it": start from what the picked credits hold.
    if (amountAuto) {
      const total = round2(allCreditRows.filter((r) => next.includes(r.id)).reduce((sum, r) => sum + r.room, 0))
      setValue('amount', total > 0 ? String(total) : '')
    }
  }

  function editLink(id: string, value: string) {
    const base = manual ?? Object.fromEntries(selectedRows.map((r) => [r.id, String(autoSplit[r.id] ?? 0)]))
    setManual({ ...base, [id]: value })
  }

  // An expense fronted for others can take advances already received: picked
  // here, linked oldest first by the backend in the same commit.
  const takesAdvances = effectiveType === 'expense' && !isRefund && !!lentEnabled
  const { data: pendingAdvances } = useAdvances(takesAdvances)
  const [settleIds, setSettleIds] = useState<string[]>([])
  const advanceCandidates = (pendingAdvances ?? []).filter((a) => !currencyValue || a.currency === currencyValue.toUpperCase())
  const pickedAdvances = advanceCandidates.filter((a) => settleIds.includes(a.id)).sort((a, b) => a.date.localeCompare(b.date))
  const advancesTotal = round2(pickedAdvances.reduce((sum, a) => sum + toNumber(a.amount), 0))
  // What the credit can still take: the fronted share, less what already came
  // back when editing.
  const creditRoom = round2(parseAmount(lentAmount) - (transaction ? toNumber(transaction.repaid_amount) : 0))
  // Oldest first, as the backend links them: one that finds the credit closed is refused.
  let advanceProblem: string | null = null
  {
    let left = creditRoom
    for (const a of pickedAdvances) {
      if (!(left > 0)) {
        advanceProblem = `«${a.description || 'Anticipo'}» non serve: il credito è già coperto dagli anticipi più vecchi`
        break
      }
      left = round2(left - toNumber(a.amount))
    }
  }
  const advancesExcess = pickedAdvances.length > 0 && Number.isFinite(creditRoom) && advancesTotal > creditRoom ? round2(advancesTotal - creditRoom) : 0

  // Returns: the user's own expenses of the last year that still have
  // something to give back, in the movement's currency.
  const { data: recentExpenses } = useAllTransactions({ type: 'expense', date_from: yearAgo() }, isRefund)
  const refundable = (t: Transaction) => Math.abs(Number(t.amount)) - toNumber(t.lent_amount) - toNumber(t.refunded_amount)
  const needle = refundSearch.trim().toLowerCase()
  const refundCandidates = (recentExpenses ?? []).filter(
    (t) =>
      Number(t.amount) < 0 &&
      (!currencyValue || t.currency === currencyValue.toUpperCase()) &&
      (refundable(t) > 0 || t.id === transaction?.refunds_transaction_id) &&
      (!needle || (t.description ?? '').toLowerCase().includes(needle)),
  )
  // Over what can still come back the backend says 422; say it while typing.
  const pickedRefund = (recentExpenses ?? []).find((t) => t.id === refundsId)
  const refundRoom = pickedRefund
    ? refundable(pickedRefund) + (transaction?.refunds_transaction_id === pickedRefund.id ? Number(transaction.amount) : 0)
    : null
  const refundTooBig = isRefund && refundRoom !== null && typedAmount > round2(refundRoom)
  // Own share, shown while typing so nobody has to subtract by hand.
  const ownShare = parseAmount(amountValue) - parseAmount(lentAmount)
  // Closed accounts refuse new movements dated after the close; a back-dated
  // fix is rare enough that reopening the account first is the way in.
  const activeAccounts = (accounts ?? []).filter((a) => !a.deleted_at && !a.closed_at)
  const isNewTransfer = !editing && type === 'transfer'
  // Giroconti are same-currency only (the backend 422s otherwise), so only
  // offer destinations that can actually receive the money.
  const fromAccount = activeAccounts.find((a) => a.id === fromAccountId)
  const destinationAccounts = activeAccounts.filter((a) => a.id !== fromAccountId && (!fromAccount || a.currency === fromAccount.currency))
  // Goals the giroconto can count for: the destination must be one of their
  // accounts (cash or a holding's), as the backend checks.
  const { data: goals } = useSavingsGoals()
  const goalChoices = isNewTransfer && toAccountId
    ? (goals ?? []).filter((g) => !g.completed_at && g.sources.some((src) => src.account_id === toAccountId))
    : []

  async function onSubmit(values: FormValues) {
    setServerError(null)
    // The form takes a positive number; the sign follows the type (expenses
    // negative), so nobody has to type a minus.
    const magnitude = Math.abs(Number(values.amount.replace(',', '.')))
    // An existing transfer keeps its own sign: the outgoing leg of a
    // giroconto (or a portfolio buy) is negative, and flipping it would read
    // as an amount edit — a 409 on a linked leg.
    // A return is the one expense that stays positive: it gives spend back.
    const negative = transaction?.type === 'transfer' ? Number(transaction.amount) < 0 : effectiveType === 'expense' && !isRefund
    const amount = negative ? `-${magnitude}` : String(magnitude)
    const override = effectiveType === 'expense' && values.necessity_level_override ? values.necessity_level_override : null
    const lent = effectiveType === 'expense' && !isRefund && values.lent_enabled ? String(parseAmount(values.lent_amount)) : null
    if (isRepaymentKind && creditProblem) {
      setShowCreditProblem(true)
      return
    }
    if (takesAdvances && advanceProblem) return
    const settle = takesAdvances && settleIds.length > 0 ? { settle_advances: settleIds } : {}
    const wasAdvance = !!transaction && isAdvance(transaction)
    // What the links leave of the amount is the excess: the backend derives it.
    const repays = isRepayment ? linked.map((r) => ({ expense_id: r.id, amount: String(linkAmounts[r.id]) })) : null
    const refunds = isRefund && values.refunds_transaction_id ? values.refunds_transaction_id : null
    const shortfallFields =
      repays && shortfall > 0 && values.close_shortfall
        ? { close_credit_shortfall: true, shortfall_category_id: values.shortfall_category_id || null }
        : {}
    const wasRepayment = !!transaction && repaysOf(transaction).length > 0
    const linksChanged =
      !!transaction &&
      linksKey(repaysOf(transaction).map((l) => ({ expense_id: l.expense_id, amount: toNumber(l.amount) }))) !==
        linksKey((repays ?? []).map((l) => ({ expense_id: l.expense_id, amount: Number(l.amount) })))
    const linkingRefund = !!refunds && (transaction?.refunds_transaction_id ?? null) !== refunds
    try {
      if (transaction) {
        await updateTransaction.mutateAsync({
          id: transaction.id,
          payload: {
            // A repayment files itself under "Rimborsi" on the backend: sending the
            // (hidden, empty) field would only ask it to pick that again.
            // Same when it stops being one and the category is still the one it was
            // given: the backend then moves it out of "Rimborsi" (kept out of the
            // income base) into "Varie".
            ...(repays || isAdvanceKind || ((wasRepayment || wasAdvance) && (values.category_id || null) === transaction.category_id)
              ? {}
              : { category_id: values.category_id || null }),
            ...(transaction.type === 'expense' && (transaction.lent_amount === null ? null : Number(transaction.lent_amount)) !== (lent === null ? null : Number(lent))
              ? { lent_amount: lent }
              : {}),
            // The split is sent whole whenever it or the amount moves: with the
            // amount alone the backend would keep the old excess.
            ...(transaction.type === 'income' && (linksChanged || (repays && Number(transaction.amount) !== Number(amount))) ? { repays: repays ?? [] } : {}),
            ...shortfallFields,
            ...(transaction.type === 'income' && wasAdvance !== isAdvanceKind ? { awaiting_credit: isAdvanceKind } : {}),
            ...settle,
            ...((transaction.refunds_transaction_id ?? null) !== refunds ? { refunds_transaction_id: refunds } : {}),
            // Only send what changed: touching amount/date recomputes the frozen
            // rate, and on a paired giroconto leg it's a 409.
            ...(Number(transaction.amount) !== Number(amount) ? { amount } : {}),
            ...(transaction.date !== values.date ? { date: values.date } : {}),
            description: values.description || null,
            // Becoming a return takes the expense's level on the backend.
            ...(linkingRefund ? {} : { necessity_level_override: override }),
          },
        })
      } else if (values.type === 'transfer') {
        await createTransfer.mutateAsync({
          from_account_id: values.account_id,
          to_account_id: values.to_account_id ?? '',
          category_id: values.category_id || null,
          amount: String(magnitude),
          date: values.date,
          description: values.description || null,
          // Only a goal still offered for the destination picked last.
          goal_id: goalChoices.some((g) => g.id === values.goal_id) ? values.goal_id : null,
        })
      } else {
        await createTransaction.mutateAsync({
          account_id: values.account_id,
          category_id: repays || isAdvanceKind ? null : values.category_id || null, // these get "Rimborsi"
          amount,
          currency: values.currency.toUpperCase(),
          date: values.date,
          description: values.description || null,
          type: effectiveType,
          necessity_level_override: override,
          ...(lent !== null ? { lent_amount: lent } : {}),
          ...(repays !== null ? { repays } : {}),
          ...(isAdvanceKind ? { awaiting_credit: true } : {}),
          ...settle,
          ...shortfallFields,
          ...(refunds !== null ? { refunds_transaction_id: refunds } : {}),
        })
      }
      onDone()
    } catch (error) {
      setServerError(apiErrorMessage(error))
    }
  }

  const accountField = register('account_id')

  return (
    <form onSubmit={handleSubmit(onSubmit)} noValidate className="flex flex-col gap-4">
      {!editing && (
        <SegmentedControl
          label="Tipo di movimento"
          options={TYPE_OPTIONS}
          value={type}
          onChange={(next) => {
            setValue('type', next)
            setValue('category_id', '')
            setValue('lent_enabled', false)
            setValue('income_kind', 'plain')
            setSelected([])
            setManual(null)
            setValue('refunds_transaction_id', '')
          }}
          className="self-start"
        />
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={isNewTransfer ? 'Da conto' : 'Conto'} htmlFor="tx-account" error={errors.account_id?.message}>
          <select
            id="tx-account"
            disabled={editing}
            aria-invalid={!!errors.account_id}
            aria-describedby={errors.account_id ? 'tx-account-msg' : undefined}
            className="field"
            {...accountField}
            onChange={(event) => {
              accountField.onChange(event)
              // Default the currency to the account's own; still editable.
              const account = activeAccounts.find((a) => a.id === event.target.value)
              if (account) setValue('currency', account.currency)
              // Drop a destination that no longer fits the new source.
              const destination = activeAccounts.find((a) => a.id === getValues('to_account_id'))
              if (destination && (destination.id === account?.id || destination.currency !== account?.currency)) setValue('to_account_id', '')
            }}
          >
            <option value="">Seleziona un conto</option>
            {(editing ? accounts ?? [] : activeAccounts).map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} · {a.currency}
              </option>
            ))}
          </select>
        </Field>

        {isNewTransfer && (
          <Field label="A conto" htmlFor="tx-to-account" error={errors.to_account_id?.message} hint={fromAccount ? `Solo conti in ${fromAccount.currency}.` : undefined}>
            <select
              id="tx-to-account"
              aria-invalid={!!errors.to_account_id}
              aria-describedby="tx-to-account-msg"
              className="field"
              {...register('to_account_id')}
            >
              <option value="">Seleziona un conto</option>
              {destinationAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} · {a.currency}
                </option>
              ))}
            </select>
          </Field>
        )}

        {goalChoices.length > 0 && (
          <Field label="Conta per l’obiettivo" htmlFor="tx-goal" hint="Facoltativo: il piano lo conta come risparmio del mese e non te lo propone di nuovo.">
            <select id="tx-goal" className="field" {...register('goal_id')}>
              <option value="">Nessuno</option>
              {goalChoices.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </Field>
        )}

        <Field label="Data" htmlFor="tx-date" error={errors.date?.message}>
          <input id="tx-date" type="date" className="field" aria-invalid={!!errors.date} {...register('date')} />
        </Field>

        <Field label="Importo" htmlFor="tx-amount" error={errors.amount?.message} hint={effectiveType === 'expense' && !isRefund ? 'Scrivi un numero positivo: il segno − lo mette il tipo.' : undefined}>
          <input
            id="tx-amount"
            inputMode="decimal"
            placeholder="0,00"
            aria-invalid={!!errors.amount}
            aria-describedby="tx-amount-msg"
            className="field tabular-nums"
            {...register('amount', { onChange: () => setAmountAuto(false) })}
          />
        </Field>

        <Field label="Valuta" htmlFor="tx-currency" error={errors.currency?.message}>
          <input id="tx-currency" maxLength={3} disabled={editing} readOnly={isNewTransfer} aria-invalid={!!errors.currency} className="field uppercase" {...register('currency')} />
        </Field>

        {/* Optional on a transfer, and no "Varie" fallback: it only organises
            giroconti, it never counts as spend. */}
        {!isRepayment && !isAdvanceKind && (
          <Field
            label="Categoria"
            htmlFor="tx-category"
            hint={
              type === 'transfer'
                ? 'Facoltativa: resta fuori da totali e piano.'
                : isRefund
                  ? 'Di solito quella della spesa: il reso la abbassa lì.'
                  : 'Se la lasci vuota finisce in “Varie”.'
            }
          >
            <CategorySelect
              id="tx-category"
              aria-describedby="tx-category-msg"
              categories={categories}
              type={effectiveType}
              emptyLabel={type === 'transfer' ? 'Nessuna' : isRefund ? 'Come la spesa (o Varie)' : 'Nessuna (Varie)'}
              {...register('category_id')}
            />
          </Field>
        )}

        {effectiveType === 'expense' && !isRefund && (
          <Field label="Livello di necessità" htmlFor="tx-necessity" hint="Solo per le eccezioni, es. una cena di lavoro sotto “Ristoranti”.">
            <select id="tx-necessity" aria-describedby="tx-necessity-msg" className="field" {...register('necessity_level_override')}>
              <option value="">Eredita dalla categoria</option>
              {(Object.keys(NECESSITY_LABELS) as NecessityLevel[]).map((level) => (
                <option key={level} value={level}>
                  {NECESSITY_LABELS[level]}
                </option>
              ))}
            </select>
          </Field>
        )}

        {effectiveType === 'expense' && !isRefund && (
          <div className="flex flex-col gap-3 sm:col-span-2">
            <label className="flex items-center gap-2 text-[14px] font-bold text-ink">
              <input type="checkbox" className="h-4 w-4" {...register('lent_enabled')} />
              Ho anticipato per altri
            </label>
            {lentEnabled && (
              <Field
                label="Quota anticipata per altri"
                htmlFor="tx-lent"
                error={errors.lent_amount?.message}
                hint={
                  ownShare >= 0 && parseAmount(lentAmount) > 0
                    ? `La tua quota è ${formatAmount(ownShare, getValues('currency') || undefined)}: è l’unica che conta come spesa. Il resto resta un credito nel patrimonio finché non te lo restituiscono.`
                    : 'La parte che non è tua: conta come spesa solo il resto.'
                }
              >
                <input
                  id="tx-lent"
                  inputMode="decimal"
                  placeholder="0,00"
                  aria-invalid={!!errors.lent_amount}
                  aria-describedby="tx-lent-msg"
                  className="field tabular-nums"
                  {...register('lent_amount')}
                />
              </Field>
            )}
            {lentEnabled && advanceCandidates.length > 0 && (
              <div className="flex flex-col gap-2">
                <span className="text-[14px] font-bold text-ink">Ti hanno già dato dei soldi in anticipo?</span>
                <ul className="flex max-h-48 flex-col overflow-y-auto rounded-lg border border-line" aria-describedby="tx-advances-msg">
                  {advanceCandidates.map((a) => (
                    <li key={a.id} className="flex items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
                      <input
                        id={`tx-advance-${a.id}`}
                        type="checkbox"
                        className="h-4 w-4 shrink-0"
                        checked={settleIds.includes(a.id)}
                        onChange={() => setSettleIds((ids) => (ids.includes(a.id) ? ids.filter((id) => id !== a.id) : [...ids, a.id]))}
                      />
                      <label htmlFor={`tx-advance-${a.id}`} className="min-w-0 flex-1 cursor-pointer">
                        <span className="block truncate text-[14px] font-bold text-ink">{a.description || 'Anticipo'}</span>
                        <span className="block text-[12px] text-ink-3">{`${a.date} · ${formatAmount(a.amount, a.currency)} ${a.currency}`}</span>
                      </label>
                    </li>
                  ))}
                </ul>
                {advanceProblem ? (
                  <p id="tx-advances-msg" role="alert" className="text-[13px] font-bold text-neg">
                    ✕ {advanceProblem}
                  </p>
                ) : (
                  <p id="tx-advances-msg" className="text-[13px] text-ink-3">
                    {advancesExcess > 0
                      ? `Gli anticipi superano la quota di ${formatAmount(advancesExcess, currencyValue || undefined)}: il credito si chiude e quella differenza conta come entrata extra.`
                      : 'Quelli che spunti diventano rimborsi di questa spesa e chiudono il credito, per quanto coprono.'}
                  </p>
                )}
              </div>
            )}
          </div>
        )}

        {canChooseKind && (
          <div className="sm:col-span-2">
            <SegmentedControl
              label="Che cos'è"
              options={kindOptions}
              value={incomeKind}
              onChange={(next) => {
                setValue('income_kind', next)
                setSelected([])
                setManual(null)
                setValue('refunds_transaction_id', '')
                setValue('close_shortfall', false)
                // Income and expense categories don't mix.
                setValue('category_id', '')
              }}
            />
            <p className="mt-1.5 text-[13px] text-ink-3">{INCOME_KIND_HINTS[incomeKind]}</p>
          </div>
        )}

        {canChooseKind && incomeKind === 'refund' && (
          <div className="flex flex-col gap-3 sm:col-span-2">
            <Field label="Cerca la spesa" htmlFor="tx-refund-search">
              <input id="tx-refund-search" className="field" placeholder="Descrizione…" {...register('refund_search')} />
            </Field>
            <Field
              label="È il reso di…"
              htmlFor="tx-refunds"
              error={errors.refunds_transaction_id?.message}
              hint={
                refundTooBig && refundRoom !== null
                  ? `Supera quello che resta rimborsabile di questa spesa (${formatAmount(refundRoom, currencyValue || undefined)}).`
                  : 'Non conta come entrata: abbassa la spesa del mese in cui arriva, nella categoria della spesa. Ultimi 12 mesi, stessa valuta.'
              }
            >
              <select
                id="tx-refunds"
                aria-invalid={!!errors.refunds_transaction_id}
                aria-describedby="tx-refunds-msg"
                className="field"
                {...register('refunds_transaction_id', {
                  onChange: (event) => {
                    const picked = (recentExpenses ?? []).find((t) => t.id === event.target.value)
                    if (!picked) return
                    setValue('currency', picked.currency)
                    setValue('category_id', picked.category_id ?? '')
                  },
                })}
              >
                <option value="">Seleziona una spesa</option>
                {transaction?.refunds_transaction_id && !refundCandidates.some((t) => t.id === transaction.refunds_transaction_id) && (
                  <option value={transaction.refunds_transaction_id}>Spesa collegata</option>
                )}
                {refundCandidates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {`${t.description || 'Spesa'} · ${t.date} · ${formatAmount(Math.abs(Number(t.amount)), t.currency)} ${t.currency} · rimborsabile ${formatAmount(refundable(t), t.currency)}`}
                  </option>
                ))}
              </select>
            </Field>
          </div>
        )}

        {canChooseKind && incomeKind === 'repayment' && (
          <div className="flex flex-col gap-2 sm:col-span-2">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-[14px] font-bold text-ink">Quali crediti chiude</span>
              {manual && selectedRows.length > 1 && (
                <button type="button" className="text-[13px] font-bold text-ink-2 underline" onClick={() => setManual(null)}>
                  Ripartisci in automatico
                </button>
              )}
            </div>
            {creditRows.length === 0 ? (
              <p className="text-[13px] text-ink-3">{`Nessun credito da incassare${currencyValue ? ` in ${currencyValue.toUpperCase()}` : ''}.`}</p>
            ) : (
              <ul className="flex max-h-64 flex-col overflow-y-auto rounded-lg border border-line" aria-describedby="tx-repays-msg">
                {creditRows.map((row) => {
                  const checked = selected.includes(row.id)
                  return (
                    <li key={row.id} className="flex items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
                      <input id={`tx-credit-${row.id}`} type="checkbox" className="h-4 w-4 shrink-0" checked={checked} onChange={() => toggleCredit(row)} />
                      <label htmlFor={`tx-credit-${row.id}`} className="min-w-0 flex-1 cursor-pointer">
                        <span className="block truncate text-[14px] font-bold text-ink">{row.label}</span>
                        <span className="block text-[12px] text-ink-3">
                          {`${row.date ? `${row.date} · ` : ''}da incassare ${formatAmount(row.room, row.currency)} ${row.currency}`}
                        </span>
                      </label>
                      {checked && selectedRows.length > 1 && (
                        <input
                          aria-label={`Quanto va a ${row.label}`}
                          inputMode="decimal"
                          className="field w-28 shrink-0 tabular-nums"
                          value={manual ? (manual[row.id] ?? '') : String(linkAmounts[row.id] ?? 0)}
                          onChange={(event) => editLink(row.id, event.target.value)}
                        />
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
            {creditProblem && (showCreditProblem || selectedRows.length > 0) ? (
              <p id="tx-repays-msg" role="alert" className="text-[13px] font-bold text-neg">
                ✕ {creditProblem}
              </p>
            ) : (
              <p id="tx-repays-msg" className="text-[13px] text-ink-3">
                {excess !== null
                  ? `${formatAmount(excess, currencyValue || undefined)} in più dei crediti: si chiudono tutti e quella differenza conta come entrata extra.`
                  : selectedRows.length > 1
                    ? 'Un solo movimento che chiude più crediti: l’importo va prima alle spese più vecchie, e puoi cambiare la ripartizione.'
                    : 'Finisce in “Rimborsi”, non conta come entrata e non cambia la spesa: chiude il credito delle spese scelte. Puoi sceglierne più di una.'}
              </p>
            )}
            {selectedRows.some((r) => !(linkAmounts[r.id] > 0)) && validAmount && (
              <p className="text-[13px] text-ink-3">I crediti a 0 restano aperti: l’importo non arriva a coprirli.</p>
            )}
          </div>
        )}

        {isRepayment && shortfall > 0 && (
          <div className="flex flex-col gap-3 sm:col-span-2">
            <label className="flex items-center gap-2 text-[14px] font-bold text-ink">
              <input
                type="checkbox"
                className="h-4 w-4"
                {...register('close_shortfall')}
              />
              {`Chiudi comunque ${linked.length > 1 ? 'i crediti' : 'il credito'}: mancano ${formatAmount(shortfall, currencyValue || undefined)}`}
            </label>
            {closeShortfall ? (
              <Field
                label="Categoria della differenza"
                htmlFor="tx-shortfall-category"
                hint="La differenza diventa una tua spesa in questo mese; il saldo del conto non cambia. Senza una scelta va nella categoria di ogni spesa."
              >
                <CategorySelect
                  id="tx-shortfall-category"
                  aria-describedby="tx-shortfall-category-msg"
                  categories={categories}
                  type="expense"
                  emptyLabel="Quella di ogni spesa"
                  {...register('shortfall_category_id')}
                />
              </Field>
            ) : (
              <p className="text-[13px] text-ink-3">Se non la chiudi, il resto resta un credito da incassare.</p>
            )}
          </div>
        )}

        <Field label="Descrizione" htmlFor="tx-description" className="sm:col-span-2">
          <input id="tx-description" className="field" {...register('description')} />
        </Field>
      </div>

      {/* Money leaving an account: an expense, or the outgoing side of a new giroconto. */}
      {!editing && (type === 'expense' || type === 'transfer') && fromAccountId && (
        <CommitmentWarning accountId={fromAccountId} outflow={parseAmount(amountValue)} currency={currencyValue || fromAccount?.currency || ''} />
      )}

      {serverError && <ErrorBlock>{serverError}</ErrorBlock>}

      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onDone}>Annulla</Button>
        <Button type="submit" variant="primary" disabled={isSubmitting}>
          {isSubmitting ? 'Salvataggio…' : editing ? 'Salva modifiche' : isNewTransfer ? 'Crea giroconto' : 'Crea transazione'}
        </Button>
      </div>
    </form>
  )
}

export function TransactionFormDialog({ open, onClose, transaction }: Props) {
  return (
    <Dialog open={open} onClose={onClose} size="md" title={transaction ? 'Modifica transazione' : 'Nuova transazione'}>
      {/* Keyed so each opening starts from fresh defaults. */}
      <TransactionForm key={transaction?.id ?? 'new'} transaction={transaction} onDone={onClose} />
    </Dialog>
  )
}
