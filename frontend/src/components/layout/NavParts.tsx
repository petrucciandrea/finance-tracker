/** Amber count next to a section that has something waiting (Varie to assign, levels to set). */
export function Badge({ count, label }: { count?: number; label?: string }) {
  if (!count) return null
  return (
    <>
      <span
        aria-hidden="true"
        className="grid h-5 min-w-5 place-items-center rounded-full bg-warn-soft px-1.5 text-[11px] font-extrabold text-warn tabular-nums"
      >
        {count > 99 ? '99+' : count}
      </span>
      <span className="sr-only">, {label}</span>
    </>
  )
}

/** The same signal where a number has no room: on an icon (collapsed sidebar, tab bar). */
export function BadgeDot({ count, label }: { count?: number; label?: string }) {
  if (!count) return null
  return (
    <>
      <span
        aria-hidden="true"
        className="absolute -top-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-card bg-warn"
      />
      <span className="sr-only">, {label}</span>
    </>
  )
}

export function Avatar({ text, strong = false, size = 34 }: { text: string; strong?: boolean; size?: number }) {
  return (
    <span
      aria-hidden="true"
      style={{ width: size, height: size }}
      className={`grid flex-none place-items-center rounded-full text-[12px] font-extrabold ${
        strong ? 'bg-accent text-on-accent' : 'bg-accent-soft text-accent'
      }`}
    >
      {text}
    </span>
  )
}

export const menuItemClass =
  'flex min-h-11 w-full cursor-pointer items-center gap-2.5 rounded-[10px] px-3 text-left text-[14px] font-semibold text-ink hover:bg-card-2'
