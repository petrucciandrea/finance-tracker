import { useCallback, useId, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Avatar, menuItemClass } from '@/components/layout/NavParts'
import { ThemeChooser } from '@/components/layout/ThemeChooser'
import { ChevronDownIcon, LogOutIcon, UserIcon } from '@/components/ui/Icon'
import { useAuth } from '@/hooks/useAuth'
import { useDismiss } from '@/hooks/useDismiss'
import { displayName, initials } from '@/lib/format'

/**
 * The avatar and its menu (profile, theme, logout). The email lives only
 * inside the menu, truncated: in a bar a long address pushed the sections
 * into each other. `placement` says where the button sits, so the menu
 * opens downwards from the phone's top bar and upwards from the bottom of
 * the sidebar.
 */
export function AccountMenu({ placement, compact = false }: { placement: 'top-bar' | 'sidebar'; compact?: boolean }) {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  // Remembers the path it was opened on: navigating closes it without an effect.
  const [openAt, setOpenAt] = useState<string | null>(null)
  const open = openAt === location.pathname
  const buttonRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const refs = useMemo(() => [buttonRef, panelRef], [])
  const close = useCallback(() => setOpenAt(null), [])
  useDismiss(open, refs, close)
  const panelId = useId()

  if (!user) return null
  const name = displayName(user.first_name, user.last_name, user.email)
  const avatar = initials(user.first_name, user.last_name, user.email)
  const inSidebar = placement === 'sidebar'

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  return (
    <div className="relative">
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpenAt(open ? null : location.pathname)}
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={`Account di ${name}, ${user.email}`}
        title={compact ? name : undefined}
        className={`flex min-h-11 cursor-pointer items-center gap-2.5 text-left text-ink hover:bg-card-2 ${
          inSidebar ? `w-full rounded-[12px] ${compact ? 'justify-center p-1' : 'p-1.5 pr-2.5'}` : 'rounded-full p-1'
        }`}
      >
        <Avatar text={avatar} size={inSidebar ? 34 : 36} />
        {inSidebar && !compact && (
          <>
            <span className="min-w-0 flex-1 leading-[1.2]">
              <span className="block truncate text-[13px] font-extrabold">{name}</span>
              <span className="block text-[12px] text-ink-3">Valuta {user.base_currency}</span>
            </span>
            <ChevronDownIcon className={`h-3.5 w-3.5 flex-none text-ink-3 transition-transform ${open ? '' : 'rotate-180'}`} />
          </>
        )}
      </button>

      {open && (
        <div
          ref={panelRef}
          id={panelId}
          className={`absolute z-40 w-[min(290px,calc(100vw-24px))] rounded-[14px] border border-line bg-card p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.18)] ${
            inSidebar ? 'bottom-[calc(100%+8px)] left-0' : 'top-[calc(100%+8px)] right-0'
          }`}
        >
          <div className="mb-1.5 border-b border-line px-3 pt-2.5 pb-3">
            <div className="truncate font-extrabold">{name}</div>
            <div className="truncate text-[13px] text-ink-3" title={user.email}>
              {user.email}
            </div>
            <div className="mt-1.5 text-[12px] font-bold text-ink-2">Valuta base {user.base_currency}</div>
          </div>
          <Link to="/profile" className={menuItemClass}>
            <UserIcon className="h-[18px] w-[18px]" />
            Profilo e impostazioni
          </Link>
          <div className="px-3 py-2">
            <div className="mb-1.5 text-[12px] font-bold text-ink-3">Tema</div>
            <ThemeChooser className="w-full [&>button]:flex-1" />
          </div>
          <button type="button" onClick={handleLogout} className={menuItemClass}>
            <LogOutIcon className="h-[18px] w-[18px]" />
            Esci
          </button>
        </div>
      )}
    </div>
  )
}
