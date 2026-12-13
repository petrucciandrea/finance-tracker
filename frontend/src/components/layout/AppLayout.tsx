import { useEffect } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { AlertsBanner } from '@/components/layout/AlertsBanner'
import { LegalFooter } from '@/components/layout/LegalFooter'
import { MobileTabBar, MobileTopBar } from '@/components/layout/MobileNav'
import { Sidebar } from '@/components/layout/Sidebar'
import { useNavGroups } from '@/components/layout/navigation'
import { useAuth } from '@/hooks/useAuth'
import { useSidebarCollapsed } from '@/hooks/useSidebarCollapsed'

/**
 * Shell for every protected page. From lg up a sidebar holds the sections,
 * grouped; below it a slim top bar (page name, hide amounts, avatar) and a
 * bottom tab bar with "Altro" for the rest. It replaced a single top bar
 * whose ten sections and account chip (name + email) overlapped at laptop
 * widths, and ran out of room at every new section.
 */
export function AppLayout() {
  const { user } = useAuth()
  const location = useLocation()
  const groups = useNavGroups()
  const [collapsed, toggleCollapsed] = useSidebarCollapsed()

  // BrowserRouter keeps the window's scroll across navigations, so a new
  // page would open wherever the previous one was left (e.g. mid-dashboard
  // after logging in from the scrolled-down mobile form). Query-string
  // changes (filters, pagination) deliberately keep the position.
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [location.pathname])

  if (!user) return null // ProtectedRoute guarantees a user; this narrows the type.
  const hidden = user.hide_amounts

  return (
    <div className="flex min-h-screen">
      <Sidebar groups={groups} collapsed={collapsed} onToggle={toggleCollapsed} />

      <div className="flex min-w-0 flex-1 flex-col">
        <MobileTopBar groups={groups} />
        <main className="w-full flex-1 px-4 pt-[22px] pb-12 sm:px-5 lg:px-8 lg:pt-7 print:p-0">
          <div className="mx-auto flex max-w-[1200px] flex-col gap-4">
            {/* Outside the re-keyed outlet so dismissals survive the toggle;
                re-keyed itself so its amounts follow it. */}
            <div className="contents print:hidden">
              <AlertsBanner key={hidden ? 'alerts-hidden' : 'alerts-shown'} />
            </div>
            {/* Remount on toggle: the formatters read the flag at render time,
                and memoised rows or chart tooltips wouldn't re-render on their
                own. Query data is cached and filters live in the URL, so
                only transient UI state (an open row, a draft) is lost. */}
            <Outlet key={hidden ? 'amounts-hidden' : 'amounts-shown'} />
          </div>
        </main>
        {/* Below lg its bottom padding clears the fixed tab bar (56 px + the iPhone's home indicator). */}
        <LegalFooter className="pb-[calc(56px+env(safe-area-inset-bottom)+24px)] lg:pb-6 print:hidden" />
      </div>

      <MobileTabBar groups={groups} />
    </div>
  )
}
