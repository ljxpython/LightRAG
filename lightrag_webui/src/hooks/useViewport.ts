import { useSyncExternalStore } from 'react'

export type ViewportTier = 'mobile' | 'tablet' | 'compact-desktop' | 'desktop' | 'wide'

export interface ViewportState {
  width: number
  tier: ViewportTier
  isMobile: boolean
  isTablet: boolean
  isCompactDesktop: boolean
  isDesktop: boolean
  isWide: boolean
}

export function resolveViewportTier(width: number): ViewportTier {
  if (width < 768) return 'mobile'
  if (width < 1024) return 'tablet'
  if (width < 1366) return 'compact-desktop'
  if (width < 1920) return 'desktop'
  return 'wide'
}

export function buildViewportState(width: number): ViewportState {
  const tier = resolveViewportTier(width)
  return {
    width,
    tier,
    isMobile: width < 1024,
    isTablet: tier === 'tablet',
    isCompactDesktop: tier === 'compact-desktop',
    isDesktop: width >= 1024,
    isWide: tier === 'wide'
  }
}

const DEFAULT_WIDTH = 1440
const BREAKPOINT_QUERIES = [
  '(max-width: 767px)',
  '(min-width: 768px) and (max-width: 1023px)',
  '(min-width: 1024px) and (max-width: 1365px)',
  '(min-width: 1366px) and (max-width: 1919px)',
  '(min-width: 1920px)'
]

function getSnapshotWidth(): number {
  if (typeof window === 'undefined') return DEFAULT_WIDTH
  return window.innerWidth
}

function subscribe(callback: () => void): () => void {
  if (typeof window === 'undefined') return () => {}
  const mqls =
    typeof window.matchMedia === 'function'
      ? BREAKPOINT_QUERIES.map((q) => window.matchMedia(q))
      : []
  for (const mql of mqls) {
    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', callback)
    } else if (typeof mql.addListener === 'function') {
      mql.addListener(callback)
    }
  }
  window.addEventListener('resize', callback, { passive: true })
  return () => {
    for (const mql of mqls) {
      if (typeof mql.removeEventListener === 'function') {
        mql.removeEventListener('change', callback)
      } else if (typeof mql.removeListener === 'function') {
        mql.removeListener(callback)
      }
    }
    window.removeEventListener('resize', callback)
  }
}

/**
 * Lightweight zero-dependency viewport tier hook built on matchMedia + useSyncExternalStore.
 * Treats widths < 1024px as mobile shell mode (drawer navigation) and 1024-1365px as
 * compact-desktop (MacBook 1280x800 class).
 */
export function useViewport(): ViewportState {
  const width = useSyncExternalStore(subscribe, getSnapshotWidth, () => DEFAULT_WIDTH)
  return buildViewportState(width)
}

export default useViewport
