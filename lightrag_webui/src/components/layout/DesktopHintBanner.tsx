import { useState } from 'react'
import { MonitorIcon, XIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

interface DesktopHintBannerProps {
  message?: string
  className?: string
}

/**
 * Lightweight dismissible banner shown only below lg (1024px) for P2
 * desktop-first views (graph canvas, wide evaluation matrix, diagnosis drawer).
 */
export default function DesktopHintBanner({
  message = '当前页面信息密度较高，建议使用桌面端或横屏浏览以获得完整体验。',
  className
}: DesktopHintBannerProps) {
  const [dismissed, setDismissed] = useState(false)
  if (dismissed) return null

  return (
    <div
      role="status"
      className={cn(
        'lg:hidden flex items-start gap-2 border-b border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300 shrink-0',
        className
      )}
    >
      <MonitorIcon className="size-4 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" aria-hidden="true" />
      <span className="flex-1 min-w-0 leading-snug">{message}</span>
      <button
        type="button"
        onClick={() => setDismissed(true)}
        aria-label="关闭桌面端提示"
        className="shrink-0 rounded p-0.5 hover:bg-amber-500/20 transition-colors cursor-pointer"
      >
        <XIcon className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  )
}
