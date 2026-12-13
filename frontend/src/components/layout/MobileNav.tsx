import { useCallback, useId, useMemo, useRef, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { AccountMenu } from '@/components/layout/AccountMenu'
import { Badge, BadgeDot } from '@/components/layout/NavParts'
import { ThemeChooser } from '@/components/layout/ThemeChooser'
import { TAB_PATHS, currentItem, isActivePath, type NavGroup } from '@/components/layout/navigation'
import { EyeIcon, EyeOffIcon, LogOutIcon, MoreIcon } from '@/components/ui/Icon'
import { useAuth } from '@/hooks/useAuth'
import { useDismiss } from '@/hooks/useDismiss'

/**
 * Phone and tablet top bar (below lg): the page's name, the amounts toggle
 * (most useful on a phone, in public) and the avatar. The sections are in
 * the tab bar at the bottom, within reach of a thumb.
 */
export function MobileTopBar({ groups }: { groups: NavGroup[] }) {
  const { user, setHideAmounts } = useAuth()
  const location = useLocation()
  if (!user) return null

  const hidden = user.hide_amounts
  const amountsLabel = hidden ? 'Mostra importi' : 'Nascondi importi'

  return (
    <header className="sticky top-0 z-20 border-b border-line bg-card lg:hidden print:hidden">
      <div className="flex h-14 items-center gap-2.5 px-3 sm:px-5">
        <Link to="/" aria-label="Finanze, panoramica" className="flex-none">
          <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-lg bg-accent text-[15px] font-extrabold text-on-accent">
            F
          </span>
        </Link>
        {/* The page's own <h1> is visually hidden below lg; this is its visual stand-in. */}
        <p aria-hidden="true" className="min-w-0 flex-1 truncate text-[17px] font-extrabold">
          {currentItem(groups, location.pathname)?.label ?? ''}
        </p>
        <button
          type="button"
          onClick={() => setHideAmounts(!hidden)}
          aria-label={amountsLabel}
          title={amountsLabel}
          className="grid h-10 w-10 flex-none cursor-pointer place-items-center rounded-[10px] border border-line text-ink hover:bg-card-2"
        >
          {hidden ? <EyeOffIcon className="h-[18px] w-[18px]" /> : <EyeIcon className="h-[18px] w-[18px]" />}
        </button>
        <AccountMenu placement="top-bar" />
      </div>
    </header>
  )
}

const tabClass = (active: boolean) =>
  `flex min-h-14 w-full cursor-pointer flex-col items-center justify-center gap-1 text-[11px] leading-none max-[359px]:text-[10px] ${
    active ? 'font-extrabold text-accent' : 'font-semibold text-ink-3 hover:text-ink'
  }`

/**
 * Bottom tab bar (below lg): the four pages opened most, then "Altro", a
 * sheet with every other section grouped as in the sidebar, plus theme and
 * logout.
 */
export function MobileTabBar({ groups }: { groups: NavGroup[] }) {
  const { logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  // Remembers the path it was opened on: navigating closes it without an effect.
  const [openAt, setOpenAt] = useState<string | null>(null)
  const open = openAt === location.pathname
  const buttonRef = useRef<HTMLButtonElement>(null)
  const sheetRef = useRef<HTMLDivElement>(null)
  const refs = useMemo(() => [buttonRef, sheetRef], [])
  const close = useCallback(() => setOpenAt(null), [])
  useDismiss(open, refs, close)
  const sheetId = useId()

  const all = groups.flatMap((group) => group.items)
  const tabs = TAB_PATHS.map((path) => all.find((item) => item.to === path)).filter((item) => item !== undefined)
  const moreGroups = groups
    .map((group) => ({ ...group, items: group.items.filter((item) => !TAB_PATHS.includes(item.to)) }))
    .filter((group) => group.items.length > 0)
  const moreItems = moreGroups.flatMap((group) => group.items)
  const moreActive = moreItems.some((item) => isActivePath(item.to, location.pathname))
  const moreBadge = moreItems.reduce((sum, item) => sum + (item.badge ?? 0), 0)

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  return (
    <>
      {open && (
        <>
          {/* Scrim under the sheet and above the page; clicks on it are caught by useDismiss. */}
          <div aria-hidden="true" className="fixed inset-0 z-20 bg-[rgba(16,24,40,0.45)] lg:hidden dark:bg-black/60" />
          <div
            ref={sheetRef}
            id={sheetId}
            className="fixed inset-x-0 bottom-[calc(56px+env(safe-area-inset-bottom))] z-30 mx-auto max-h-[calc(100dvh-140px)] max-w-[640px] overflow-y-auto rounded-t-[20px] border-t border-line bg-card px-3 pt-3 pb-3 shadow-[0_-16px_40px_rgba(0,0,0,0.25)] lg:hidden print:hidden"
          >
            <nav aria-label="Altre sezioni">
              {moreGroups.map((group) => (
                <div key={group.id} className="mt-3 first:mt-0">
                  {group.title && (
                    <p className="px-3 pb-1 text-[11px] font-extrabold tracking-[0.06em] text-ink-3 uppercase">{group.title}</p>
                  )}
                  <ul className="flex flex-col gap-0.5">
                    {group.items.map((item) => (
                      <li key={item.to}>
                        <NavLink
                          to={item.to}
                          className={({ isActive }) =>
                            `flex min-h-12 items-center gap-3 rounded-xl px-3 text-[15px] ${
                              isActive ? 'bg-accent-soft font-extrabold text-accent' : 'font-semibold text-ink hover:bg-card-2'
                            }`
                          }
                        >
                          <item.icon className="h-5 w-5" />
                          <span className="flex-1">{item.label}</span>
                          <Badge count={item.badge} label={item.badgeLabel} />
                        </NavLink>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </nav>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line px-1 pt-3">
              <ThemeChooser size="md" />
              <button
                type="button"
                onClick={handleLogout}
                className="flex min-h-11 cursor-pointer items-center gap-2 rounded-xl bg-card-2 px-4 font-semibold"
              >
                <LogOutIcon className="h-[18px] w-[18px]" />
                Esci
              </button>
            </div>
          </div>
        </>
      )}

      <nav
        aria-label="Principale"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-card pb-[env(safe-area-inset-bottom)] lg:hidden print:hidden"
      >
        <ul className="mx-auto grid max-w-[640px] grid-cols-5">
          {tabs.map((item) => (
            <li key={item.to}>
              <NavLink to={item.to} end={item.to === '/'} className={({ isActive }) => tabClass(isActive && !open)}>
                <span className="relative">
                  <item.icon className="h-[22px] w-[22px]" />
                  <BadgeDot count={item.badge} label={item.badgeLabel} />
                </span>
                <span className="max-w-full truncate px-0.5 leading-[1.3]">{item.label}</span>
              </NavLink>
            </li>
          ))}
          <li>
            <button
              ref={buttonRef}
              type="button"
              onClick={() => setOpenAt(open ? null : location.pathname)}
              aria-expanded={open}
              aria-controls={sheetId}
              className={tabClass(open || moreActive)}
            >
              <span className="relative">
                <MoreIcon className="h-[22px] w-[22px]" />
                <BadgeDot count={moreBadge} label="da controllare in Altro" />
              </span>
              <span className="leading-[1.3]">Altro</span>
            </button>
          </li>
        </ul>
      </nav>
    </>
  )
}
