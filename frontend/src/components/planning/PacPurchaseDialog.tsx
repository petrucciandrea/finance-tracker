/**
 * Record a PAC product's purchase from the plan: the portfolio's own buy,
 * with account, product and date already filled in. The app can't place the
 * order: this writes what the broker executed (or is about to), so the row
 * reads "Fatto" and the broker's cash goes down by the same amount.
 */
import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { ErrorBlock } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { useCreateAssetTransaction } from '@/hooks/useAssetTransactions'
import { PLANNING_KEY } from '@/hooks/usePlanning'
import { apiErrorMessage } from '@/lib/apiError'
import { formatAmount, formatShortDate, toISODate, toNumber } from '@/lib/format'
import type { PacProduct } from '@/types'

const decimal = (v: string) => v.trim().replace(',', '.')
const positive = (v: string) => v !== '' && Number.isFinite(Number(v)) && Number(v) > 0

/**
 * A quantity that spends about `amount` at `price`, rounded down so the
 * suggestion never exceeds it: fractions to 4 decimals (most brokers sell
 * fractional ETF shares in a PAC), 6 for crypto. Only a suggestion: the
 * user types what was actually executed.
 */
function suggestedQuantity(amount: number, price: number, crypto: boolean): string {
  if (amount <= 0 || price <= 0) return ''
  const digits = crypto ? 6 : 4
  const factor = 10 ** digits
  const quantity = Math.floor((amount / price) * factor) / factor
  return quantity > 0 ? String(quantity) : ''
}

function PurchaseForm({ product, currency, onDone }: { product: PacProduct; currency: string; onDone: () => void }) {
  const queryClient = useQueryClient()
  const create = useCreateAssetTransaction()
  const remaining = Math.max(0, toNumber(product.monthly_amount) - toNumber(product.bought_amount))
  const assetCurrency = product.asset_currency ?? currency
  const sameCurrency = assetCurrency === currency
  const initialPrice = product.last_price ? String(Number(product.last_price)) : ''
  const [date, setDate] = useState(toISODate(new Date()))
  const [price, setPrice] = useState(initialPrice)
  // Converting needs the day's rate, which only the server has: in another
  // currency the quantity is left to the user.
  const [quantity, setQuantity] = useState(
    sameCurrency && initialPrice ? suggestedQuantity(remaining, Number(initialPrice), product.asset_type === 'crypto') : '',
  )
  const [fee, setFee] = useState('')
  const [error, setError] = useState<string | null>(null)

  const valid = positive(decimal(quantity)) && positive(decimal(price)) && (fee.trim() === '' || Number(decimal(fee)) >= 0)
  const total = valid ? Number(decimal(quantity)) * Number(decimal(price)) + (fee.trim() ? Number(decimal(fee)) : 0) : null

  async function submit() {
    setError(null)
    try {
      await create.mutateAsync({
        account_id: product.account_id,
        symbol: product.symbol,
        asset_type: product.asset_type ?? 'etf',
        type: 'buy',
        quantity: decimal(quantity),
        price: decimal(price),
        fee: fee.trim() ? decimal(fee) : undefined,
        date,
      })
      // The row's status and the pillars are read from the portfolio's buys.
      queryClient.invalidateQueries({ queryKey: PLANNING_KEY })
      onDone()
    } catch (e) {
      setError(apiErrorMessage(e, 'Impossibile registrare l’acquisto.'))
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-[14px] text-ink-2">
        Da investire questo mese:{' '}
        <b className="text-ink tabular-nums">
          {formatAmount(String(remaining), currency)} {currency}
        </b>{' '}
        su {product.account_name}.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Data" htmlFor="pac-buy-date">
          <input id="pac-buy-date" type="date" className="field" max={toISODate(new Date())} value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field
          label={`Prezzo (${assetCurrency})`}
          htmlFor="pac-buy-price"
          hint={product.last_price_date ? `Ultima quotazione salvata: ${formatShortDate(product.last_price_date)}` : undefined}
        >
          <input id="pac-buy-price" inputMode="decimal" className="field" value={price} onChange={(e) => setPrice(e.target.value)} />
        </Field>
        <Field label="Quantità" htmlFor="pac-buy-quantity" hint={sameCurrency ? 'Suggerita dall’importo: scrivi quella eseguita.' : undefined}>
          <input id="pac-buy-quantity" inputMode="decimal" className="field" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
        </Field>
        <Field label={`Commissioni (${assetCurrency}, facoltative)`} htmlFor="pac-buy-fee">
          <input id="pac-buy-fee" inputMode="decimal" className="field" value={fee} onChange={(e) => setFee(e.target.value)} placeholder="0" />
        </Field>
      </div>
      {total !== null && (
        <p className="text-[13px] text-ink-2 tabular-nums">
          Totale: <b className="text-ink">{formatAmount(total.toFixed(2), assetCurrency)} {assetCurrency}</b>, esce dalla liquidità di{' '}
          {product.account_name}.
        </p>
      )}
      {error && <ErrorBlock>{error}</ErrorBlock>}
      <div className="flex justify-end gap-2">
        <Button onClick={onDone}>Annulla</Button>
        <Button variant="primary" onClick={submit} disabled={!valid || create.isPending}>
          {create.isPending ? 'Registrazione…' : 'Registra acquisto'}
        </Button>
      </div>
    </div>
  )
}

export function PacPurchaseDialog({ product, currency, onClose }: { product: PacProduct | null; currency: string; onClose: () => void }) {
  return (
    <Dialog
      open={!!product}
      onClose={onClose}
      size="md"
      title={`Acquisto di ${product?.symbol ?? ''}`}
      description="L’app non invia ordini al broker: registra qui l’acquisto che hai fatto (o stai facendo), con i dati eseguiti."
    >
      {product && <PurchaseForm key={product.source_id} product={product} currency={currency} onDone={onClose} />}
    </Dialog>
  )
}
