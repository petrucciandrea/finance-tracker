import type { ComponentType, SVGProps } from 'react'
import { Link, NavLink } from 'react-router-dom'
import { AccountMenu } from '@/components/layout/AccountMenu'
import { Badge, BadgeDot } from '@/components/layout/NavParts'
import type { NavGroup } from '@/components/layout/navigation'
import { ChevronLeftIcon, ChevronRightIcon, EyeIcon, EyeOffIcon, MoonIcon, SunIcon } from '@/components/ui/Icon'
import { useAuth } from '@/hooks/useAuth'
import { useTheme } from '@/hooks/useTheme'

function ToolButton({
  icon: Icon,
  label,
  onClick,
}: {
  icon: ComponentType<SVGProps<SVGSVGElement>>
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="grid h-10 w-10 flex-none cursor-pointer place-items-center rounded-[10px] text-ink-2 hover:bg-card-2 hover:text-ink"
    >
      <Icon className="h-[18px] w-[18px]" />
    </button>
  )
}

/**
 * Desktop navigation (lg and up): the sections grouped down the left edge, so
 * a new page adds a row instead of crowding a top bar. Collapsible to icons
 * on narrower screens; the tools that used to sit at the top right (hide
 * amounts, theme, account) are at its foot.
 */
export function Sidebar({ groups, collapsed, onToggle }: { groups: NavGroup[]; collapsed: boolean; onToggle: () => void }) {
  const { user, setHideAmounts } = useAuth()
  const { resolved, setPreference } = useTheme()
  if (!user) return null

  const hidden = user.hide_amounts
  const nextTheme = resolved === 'dark' ? 'light' : 'dark'

  return (
    <aside
      className={`sticky top-0 hidden h-dvh flex-none flex-col border-r border-line bg-card lg:flex print:hidden ${
        collapsed ? 'w-[76px]' : 'w-[236px]'
      }`}
    >
      <Link
        to="/"
        aria-label="Finanze, panoramica"
        className={`flex h-16 flex-none items-center gap-2.5 text-[17px] font-extrabold text-ink ${collapsed ? 'justify-center' : 'px-6'}`}
      >
        <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-lg bg-accent text-[15px] text-on-accent">
          F
        </span>
        {!collapsed && <span aria-hidden="true">Finanze</span>}
      </Link>

      <nav aria-label="Principale" className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        {groups.map((group) => {
          const headingId = `nav-${group.id}`
          return (
            <div key={group.id} className="mt-4 first:mt-1">
              {group.title &&
                (collapsed ? (
                  <div aria-hidden="true" className="mx-2 mb-3 border-t border-line" />
                ) : (
                  <p id={headingId} className="px-3 pb-1.5 text-[11px] font-extrabold tracking-[0.06em] text-ink-3 uppercase">
                    {group.title}
                  </p>
                ))}
              <ul
                aria-labelledby={group.title && !collapsed ? headingId : undefined}
                aria-label={group.title && collapsed ? group.title : undefined}
                className="flex flex-col gap-0.5"
              >
                {group.items.map((item) => (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      end={item.to === '/'}
                      title={collapsed ? item.label : undefined}
                      className={({ isActive }) =>
                        `flex min-h-10 items-center rounded-[10px] text-[14px] ${collapsed ? 'justify-center' : 'gap-3 px-3'} ${
                          isActive
                            ? 'bg-accent-soft font-extrabold text-accent'
                            : 'font-semibold text-ink-2 hover:bg-card-2 hover:text-ink'
                        }`
                      }
                    >
                      <span className="relative flex-none">
                        <item.icon className="h-[18px] w-[18px]" />
                        {collapsed && <BadgeDot count={item.badge} label={item.badgeLabel} />}
                      </span>
                      {collapsed ? (
                        <span className="sr-only">{item.label}</span>
                      ) : (
                        <>
                          <span className="min-w-0 flex-1 truncate">{item.label}</span>
                          <Badge count={item.badge} label={item.badgeLabel} />
                        </>
                      )}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          )
        })}
      </nav>

      {/* One row of icons (a column when collapsed): as labelled rows they
          pushed the last sections below the fold on a 800 px tall screen. */}
      <div className="flex-none border-t border-line px-3 pt-2 pb-3">
        <div className={`flex items-center gap-1 ${collapsed ? 'flex-col' : ''}`}>
          <ToolButton
            icon={hidden ? EyeOffIcon : EyeIcon}
            label={hidden ? 'Mostra importi' : 'Nascondi importi'}
            onClick={() => setHideAmounts(!hidden)}
          />
          <ToolButton
            icon={nextTheme === 'dark' ? MoonIcon : SunIcon}
            label={nextTheme === 'dark' ? 'Passa al tema scuro' : 'Passa al tema chiaro'}
            onClick={() => setPreference(nextTheme)}
          />
          {!collapsed && <span className="flex-1" />}
          <ToolButton
            icon={collapsed ? ChevronRightIcon : ChevronLeftIcon}
            label={collapsed ? 'Espandi menu' : 'Riduci menu'}
            onClick={onToggle}
          />
        </div>
        <div className="mt-2 border-t border-line pt-2">
          <AccountMenu placement="sidebar" compact={collapsed} />
        </div>
      </div>
    </aside>
  )
}
