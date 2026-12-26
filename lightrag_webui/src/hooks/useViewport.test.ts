import { describe, expect, test } from 'bun:test'
import { buildViewportState, resolveViewportTier } from './useViewport'

describe('useViewport tier boundaries', () => {
  test('classifies mobile, tablet, compact-desktop, desktop, and wide accurately', () => {
    expect(resolveViewportTier(375)).toBe('mobile')
    expect(resolveViewportTier(767)).toBe('mobile')
    expect(resolveViewportTier(768)).toBe('tablet')
    expect(resolveViewportTier(1023)).toBe('tablet')
    expect(resolveViewportTier(1024)).toBe('compact-desktop')
    expect(resolveViewportTier(1280)).toBe('compact-desktop')
    expect(resolveViewportTier(1365)).toBe('compact-desktop')
    expect(resolveViewportTier(1366)).toBe('desktop')
    expect(resolveViewportTier(1440)).toBe('desktop')
    expect(resolveViewportTier(1919)).toBe('desktop')
    expect(resolveViewportTier(1920)).toBe('wide')
    expect(resolveViewportTier(2560)).toBe('wide')
  })

  test('exposes consistent boolean flags for shell decisions', () => {
    const mobile = buildViewportState(390)
    expect(mobile.isMobile).toBe(true)
    expect(mobile.isDesktop).toBe(false)

    const tablet = buildViewportState(900)
    expect(tablet.isMobile).toBe(true)
    expect(tablet.isTablet).toBe(true)

    const compact = buildViewportState(1280)
    expect(compact.isMobile).toBe(false)
    expect(compact.isCompactDesktop).toBe(true)
    expect(compact.isDesktop).toBe(true)
    expect(compact.isWide).toBe(false)

    const wide = buildViewportState(1920)
    expect(wide.isWide).toBe(true)
    expect(wide.isCompactDesktop).toBe(false)
  })
})
