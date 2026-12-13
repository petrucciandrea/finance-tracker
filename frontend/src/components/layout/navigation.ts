import type { ComponentType, SVGProps } from 'react'
import {
  GemIcon,
  GridIcon,
  HomeIcon,
  InvoiceIcon,
  ListIcon,
  PlanIcon,
  ReportIcon,
  TrendIcon,
  UserIcon,
  WalletIcon,
} from '@/components/ui/Icon'
import { useAttentionCounts } from '@/hooks/useAttention'
import { useAuth } from '@/hooks/useAuth'

export interface NavItem {
  to: string
  label: string
  icon: ComponentType<SVGProps<SVGSVGElement>>
  badge?: number
  badgeLabel?: string
}

export interface NavGroup {
  id: string
  /** None for the first group: the everyday pages need no heading. */
  title?: string
  items: NavItem[]
}

/**
 * The sections, grouped. One list feeds the desktop sidebar, the phone's tab
 * bar and its "Altro" sheet, so a new page is added once. Budgets stay
 * archived: no entry and no route (see App.tsx). Categories sit under
 * settings: they are set up once and then rarely touched, unlike accounts,
 * whose balances are part of what you own.
 */
export function useNavGroups(): NavGroup[] {
  const { toAssign, toClassify } = useAttentionCounts()
  const { user } = useAuth()
  const groups: NavGroup[] = [
    {
      id: 'everyday',
      items: [
        { to: '/', label: 'Panoramica', icon: HomeIcon },
        {
          to: '/transactions',
          label: 'Movimenti',
          icon: ListIcon,
          badge: toAssign,
          badgeLabel: `${toAssign} movimenti in Varie da assegnare`,
        },
      ],
    },
    {
      id: 'plan',
      title: 'Pianificare',
      items: [
        { to: '/planning', label: 'Piano', icon: PlanIcon },
        // Unlocked by the work type chosen in the profile.
        ...(user?.work_type === 'flat_rate' ? [{ to: '/invoices', label: 'Fatture', icon: InvoiceIcon }] : []),
      ],
    },
    {
      id: 'wealth',
      title: 'Patrimonio',
      items: [
        { to: '/accounts', label: 'Conti', icon: WalletIcon },
        { to: '/portfolio', label: 'Portafoglio', icon: TrendIcon },
        { to: '/assets', label: 'Beni', icon: GemIcon },
      ],
    },
    {
      id: 'documents',
      title: 'Documenti',
      items: [{ to: '/reports', label: 'Report', icon: ReportIcon }],
    },
    {
      id: 'settings',
      title: 'Impostazioni',
      items: [
        {
          to: '/categories',
          label: 'Categorie',
          icon: GridIcon,
          badge: toClassify,
          badgeLabel: `${toClassify} categorie senza livello di necessità`,
        },
        { to: '/profile', label: 'Profilo', icon: UserIcon },
      ],
    },
  ]
  return groups
}

/** The phone's tab bar: the four pages opened most; the rest is under "Altro". */
export const TAB_PATHS = ['/', '/transactions', '/planning', '/portfolio']

export function isActivePath(to: string, pathname: string): boolean {
  if (to === '/') return pathname === '/'
  return pathname === to || pathname.startsWith(`${to}/`)
}

export function currentItem(groups: NavGroup[], pathname: string): NavItem | undefined {
  return groups.flatMap((group) => group.items).find((item) => isActivePath(item.to, pathname))
}
