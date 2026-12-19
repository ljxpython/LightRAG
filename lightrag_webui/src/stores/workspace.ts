import { create } from 'zustand'
import { persist, createJSONStorage } from 'zustand/middleware'

interface WorkspaceState {
  workspaceEpoch: number
  currentTenantId: string
  currentProjectId: string
  bumpEpoch: () => void
  setCurrentWorkspace: (tenantId: string, projectId: string) => void
}

export function readUrlPinnedWorkspace(): { tenantId: string | null; projectId: string | null } {
  if (typeof window === 'undefined') {
    return { tenantId: null, projectId: null }
  }
  try {
    const params = new URLSearchParams(window.location.search)
    const projectId = (params.get('project_id') || params.get('project') || '').trim() || null
    const tenantId = (params.get('tenant_id') || params.get('tenant') || '').trim() || null
    return { tenantId, projectId }
  } catch {
    return { tenantId: null, projectId: null }
  }
}

const initialUrlWorkspace = readUrlPinnedWorkspace()

export const useWorkspaceStore = create<WorkspaceState>()(
  persist(
    (set) => ({
      workspaceEpoch: 0,
      currentTenantId: initialUrlWorkspace.tenantId || '__default',
      currentProjectId: initialUrlWorkspace.projectId || '11111111-1111-4111-8111-111111111111',
      bumpEpoch: () => set((state) => ({ workspaceEpoch: state.workspaceEpoch + 1 })),
      setCurrentWorkspace: (tenantId: string, projectId: string) =>
        set((state) => ({
          currentTenantId: tenantId,
          currentProjectId: projectId,
          workspaceEpoch: state.workspaceEpoch + 1
        }))
    }),
    {
      name: 'lightrag-workspace-storage',
      storage: createJSONStorage(() => localStorage),
      partialize: (state) => ({
        currentTenantId: state.currentTenantId,
        currentProjectId: state.currentProjectId
      }),
      merge: (persistedState, currentState) => {
        const persisted = (persistedState as Partial<WorkspaceState> | undefined) || {}
        const pinned = readUrlPinnedWorkspace()
        return {
          ...currentState,
          ...persisted,
          // Host-supplied URL project_id/tenant_id must always beat stale localStorage
          currentTenantId: pinned.tenantId || persisted.currentTenantId || currentState.currentTenantId,
          currentProjectId: pinned.projectId || persisted.currentProjectId || currentState.currentProjectId
        }
      }
    }
  )
)
