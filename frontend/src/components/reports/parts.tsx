import type { ReactNode } from 'react'
import { formatAmount } from '@/lib/format'

// Shared pieces of the report pages: a headline figure and dense table cells
// that shrink on paper.

export function Figure({ label, value, currency, text }: { label: string; value?: string | number | null; currency?: string; text?: ReactNode }) {
  return (
    <div>
      <dt className="text-[12px] font-bold text-ink-3">{label}</dt>
      <dd className="text-[17px] font-extrabold tabular-nums print:text-[14px]">
        {text ?? (
          <>
            {formatAmount(value, currency)} <span className="ccy">{currency}</span>
          </>
        )}
      </dd>
    </div>
  )
}

export const tableClass = 'w-full border-collapse text-[13px] print:text-[10.5px]'
export const headRowClass = 'border-b border-line text-left text-[12px] text-ink-3 print:text-[10px]'
export const thClass = 'px-3 py-2.5 font-bold'
export const rowClass = 'break-inside-avoid border-b border-line last:border-b-0 align-top'
export const tdClass = 'px-3 py-2'
export const numClass = 'px-3 py-2 text-right whitespace-nowrap tabular-nums'
