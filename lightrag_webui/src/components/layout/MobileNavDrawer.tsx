import { useEffect } from 'react'
import {
  LayoutDashboardIcon,
  FolderKanbanIcon,
  Share2Icon,
  MessagesSquareIcon,
  RocketIcon,
  ActivityIcon,
  BookOpenIcon,
  ExternalLinkIcon,
  ShieldCheckIcon,
  XIcon
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { useSettingsStore, type Tab } from '@/stores/settings'
import { backendBaseUrl } from '@/lib/constants'
import EnterpriseLogo from './EnterpriseLogo'

interface MobileNavDrawerProps {
  open: boolean
  onClose: () => void
  currentTab: string
  onTabChange: (tab: Tab) => void
}

const MOBILE_NAV_ITEMS: Array<{
  id: Tab
  label: string
  labelZh: string
  icon: React.ComponentType<{ className?: string }>
}> = [
  { id: 'dashboard', label: 'Dashboard', labelZh: '资产概览', icon: LayoutDashboardIcon },
  { id: 'documents', label: 'Knowledge Hub', labelZh: '知识资产', icon: FolderKanbanIcon },
  { id: 'knowledge-graph', label: 'Graph Studio', labelZh: '图谱工坊', icon: Share2Icon },
  { id: 'retrieval', label: 'Chat Studio', labelZh: '智能问答', icon: MessagesSquareIcon },
  { id: 'release', label: 'Release Control', labelZh: '版本发布', icon: RocketIcon },
  { id: 'evaluation', label: 'Eval Studio', labelZh: '评测工坊', icon: ActivityIcon }
]

/**
 * Solid opaque left slide-out navigation drawer shown on < lg (< 1024px) viewports.
 * Intentionally avoids translucent fade-in transitions so text never ghosts over backdrop.
 */
export default function MobileNavDrawer({
  open,
  onClose,
  currentTab,
  onTabChange
}: MobileNavDrawerProps) {
  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open) return null

  const theme = useSettingsStore.getState().theme
  const apiDocsUrl = `${backendBaseUrl}/docs?theme=${theme === 'system' ? 'auto' : theme}`

  return (
    <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="导航菜单">
      <button
        type="button"
        aria-label="关闭导航菜单遮罩"
        onClick={onClose}
        className="fixed inset-0 bg-black/50 cursor-pointer"
      />
      <aside className="fixed inset-y-0 left-0 flex w-[min(280px,82vw)] flex-col border-r border-border bg-card shadow-2xl lr-safe-top lr-safe-bottom">
        <div className="flex h-14 items-center justify-between border-b border-border/60 px-4 shrink-0">
          <EnterpriseLogo size={28} withText={true} subtitle="Enterprise Studio" />
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭导航菜单"
            className="flex size-10 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground transition-colors cursor-pointer"
          >
            <XIcon className="size-5" />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-3 space-y-1">
          {MOBILE_NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const isActive = currentTab === item.id
            return (
              <button
                key={item.id}
                type="button"
                data-mobile-nav-item={item.id}
                onClick={() => {
                  onTabChange(item.id)
                  onClose()
                }}
                className={cn(
                  'flex w-full min-h-11 items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors cursor-pointer',
                  isActive
                    ? 'bg-blue-600/10 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400 font-semibold'
                    : 'text-muted-foreground hover:bg-muted/70 hover:text-foreground'
                )}
              >
                <Icon className="size-5 shrink-0" />
                <div className="flex flex-1 items-center justify-between min-w-0 text-left">
                  <span className="truncate">{item.label}</span>
                  <span className="text-xs opacity-75 ml-2 shrink-0 font-normal">{item.labelZh}</span>
                </div>
              </button>
            )
          })}

          <div className="my-2 h-px bg-border/60" />

          <a
            href={apiDocsUrl}
            target="_blank"
            rel="noopener noreferrer"
            onClick={onClose}
            className="flex w-full min-h-11 items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium text-muted-foreground hover:bg-muted/70 hover:text-foreground transition-colors"
          >
            <BookOpenIcon className="size-5 shrink-0" />
            <span className="flex-1 truncate">API 文档</span>
            <ExternalLinkIcon className="size-4 shrink-0 opacity-60" />
          </a>
        </nav>

        <div className="border-t border-border/60 p-3 shrink-0">
          <div className="rounded-xl border border-border/60 bg-muted/40 p-2.5">
            <div className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400 font-medium text-xs">
              <ShieldCheckIcon className="size-4 shrink-0" />
              <span>双轨生产网关就绪</span>
            </div>
            <p className="mt-0.5 text-[11px] text-muted-foreground">FastMCP 8001 &amp; WebUI 9621</p>
          </div>
        </div>
      </aside>
    </div>
  )
}
