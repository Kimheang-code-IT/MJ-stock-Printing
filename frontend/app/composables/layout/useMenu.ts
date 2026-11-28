import type { NavigationMenuItem } from '@nuxt/ui'
import { ROUTE_PERMISSION } from '~/utils/role/page-permissions'

const SIDEBAR_COLLAPSED_KEY = 'mj:sidebar:collapsed'
const SIDEBAR_AUTO_MQ = '(max-width: 1023px)'

/** Single source of truth for Stock & POS navigation. */
export function useMenu() {
  const { t } = useI18n()
  const open = useState('sidebar-open', () => false)
  const collapsed = useState('sidebar-collapsed', () => false)
  const manualCollapsed = useState<boolean | null>('sidebar-collapsed-manual', () => null)
  const isNarrow = useMediaQuery(SIDEBAR_AUTO_MQ)
  const hydrated = useState('sidebar-collapsed-hydrated', () => false)

  function close() { open.value = false }
  function applyAutoCollapse(narrow: boolean) { collapsed.value = manualCollapsed.value == null ? narrow : manualCollapsed.value }
  function setCollapsed(value: boolean) {
    collapsed.value = value
    manualCollapsed.value = value
    if (import.meta.client) localStorage.setItem(SIDEBAR_COLLAPSED_KEY, value ? '1' : '0')
  }

  onMounted(() => {
    if (hydrated.value) return
    hydrated.value = true
    const saved = localStorage.getItem(SIDEBAR_COLLAPSED_KEY)
    if (saved === '1' || saved === '0') {
      manualCollapsed.value = saved === '1'
      collapsed.value = manualCollapsed.value
    }
    else applyAutoCollapse(isNarrow.value)
    watch(isNarrow, applyAutoCollapse)
  })

  const pageLink = (label: string, to: string, icon?: string): NavigationMenuItem => ({ label, to, icon, exact: true, class: 'text-sm gap-2', onSelect: close })

  const auth = useAuthStore()

  function canSee(to: string) {
    const permission = ROUTE_PERMISSION[to]
    if (!permission) return true
    return auth.canAccessPage(permission)
  }

  function filterItem(item: NavigationMenuItem): NavigationMenuItem | null {
    if (item.children?.length) {
      const children = item.children.map(filterItem).filter((child): child is NavigationMenuItem => Boolean(child))
      if (!children.length) return null
      return { ...item, children }
    }
    const to = typeof item.to === 'string' ? item.to : ''
    return canSee(to) ? item : null
  }

  const group = (id: string, label: string, icon: string, children: NavigationMenuItem[]): NavigationMenuItem => ({
    label,
    icon,
    type: 'trigger',
    value: id,
    defaultOpen: true,
    class: 'mt-1 text-sm gap-2',
    children,
  })

  const links = computed<NavigationMenuItem[][]>(() => {
    // Approved navigation (docs/01): Dashboard, POS, Inventory, Sales Report,
    // Purchase Report, FINANCE group (non-clickable heading), Master Data and
    // Administration groups. Standalone return/new-purchase/debt pages are
    // row actions or returns contexts, never sidebar entries.
    const tree: NavigationMenuItem[] = [
      { label: t('app.nav.dashboard'), icon: 'i-lucide-layout-dashboard', to: '/', exact: true, class: 'text-sm gap-2', onSelect: close },
      { label: t('app.nav.pos'), icon: 'i-lucide-store', to: '/pos', class: 'text-sm gap-2', onSelect: close },
      pageLink(t('app.nav.inventory'), '/inventory', 'i-lucide-package'),
      pageLink(t('app.pages.salesReport'), '/reports/sales', 'i-lucide-chart-column'),
      pageLink(t('app.pages.purchaseReport'), '/reports/purchases', 'i-lucide-file-text'),
      group('finance', t('app.nav.finance'), 'i-lucide-wallet', [
        pageLink(t('app.finance.payments'), '/finance/payments'),
        pageLink(t('app.finance.receivables'), '/finance/receivables'),
        pageLink(t('app.finance.payables'), '/finance/payables'),
        pageLink(t('app.finance.reports'), '/finance/reports'),
        pageLink(t('app.finance.periods'), '/finance/periods'),
      ]),
      group('master-data', t('app.nav.masterData'), 'i-lucide-database', [
        pageLink(t('app.nav.categories'), '/master-data/categories'),
        pageLink(t('app.nav.brands'), '/master-data/brands'),
        pageLink(t('app.nav.uoms'), '/master-data/uoms'),
        pageLink(t('app.nav.customers'), '/master-data/customers'),
        pageLink(t('app.nav.suppliers'), '/master-data/suppliers'),
      ]),
      group('administration', t('app.nav.administration'), 'i-lucide-shield-check', [
        pageLink(t('app.pages.users'), '/administration/users'),
        pageLink(t('app.pages.roles'), '/administration/roles'),
        pageLink(t('app.pages.auditLogs'), '/administration/audit-logs'),
        pageLink(t('app.pages.documentSequences'), '/administration/document-sequences'),
        pageLink(t('app.pages.settings'), '/administration/settings'),
      ]),
    ]
    return [tree.map(filterItem).filter((item): item is NavigationMenuItem => Boolean(item)), []]
  })

  return { open, collapsed, links, close, setCollapsed }
}
