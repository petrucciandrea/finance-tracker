import { useCallback, useState } from 'react'

const STORAGE_KEY = 'sidebar-collapsed'

/**
 * Whether the desktop sidebar is reduced to icons. The user's choice is kept
 * in localStorage; before there is one, a laptop-sized window (< 1280 px)
 * starts collapsed, since the full sidebar would take a quarter of the width
 * the tables need.
 */
export function useSidebarCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(() => {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored !== null) return stored === '1'
    return window.innerWidth < 1280
  })
  const toggle = useCallback(() => {
    setCollapsed((current) => {
      const next = !current
      window.localStorage.setItem(STORAGE_KEY, next ? '1' : '0')
      return next
    })
  }, [])
  return [collapsed, toggle]
}
