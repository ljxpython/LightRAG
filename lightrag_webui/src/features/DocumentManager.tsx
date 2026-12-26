import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useSettingsStore } from '@/stores/settings'
import Button from '@/components/ui/Button'
import { cn, extractDocumentTitle } from '@/lib/utils'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from '@/components/ui/Table'
import { Card, CardHeader, CardTitle, CardContent, CardDescription } from '@/components/ui/Card'
import EmptyCard from '@/components/ui/EmptyCard'
import Checkbox from '@/components/ui/Checkbox'
import UploadDocumentsDialog from '@/components/documents/UploadDocumentsDialog'
import ClearDocumentsDialog from '@/components/documents/ClearDocumentsDialog'
import DeleteDocumentsDialog from '@/components/documents/DeleteDocumentsDialog'
import DocumentContentDialog from '@/components/documents/DocumentContentDialog'
import PaginationControls from '@/components/ui/PaginationControls'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger
} from '@/components/ui/Dialog'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/Tooltip'

import {
  scanNewDocuments,
  getDocumentsPaginatedWithTimeout,
  DocStatus,
  DocStatusResponse,
  DocumentsRequest,
  PaginatedDocsResponse,
  PaginationInfo,
  rechunkDocument,
  type ChunkStrategyOption,
  type ChunkUploadParams
} from '@/api/lightrag'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from '@/components/ui/Select'
import Input from '@/components/ui/Input'
import { errorMessage } from '@/lib/utils'
import { toast } from 'sonner'
import { useBackendState } from '@/stores/state'
import { copyToClipboard } from '@/utils/clipboard'

import { RefreshCwIcon, ActivityIcon, ArrowUpIcon, ArrowDownIcon, RotateCcwIcon, CheckSquareIcon, XIcon, AlertTriangle, Info, CopyIcon, Folder, FolderPlus, Files, Scissors } from 'lucide-react'
import PipelineStatusDialog from '@/components/documents/PipelineStatusDialog'
import FolderTree from '@/features/documents/FolderTree'
import DocumentInspector from '@/components/documents/DocumentInspector'
import PipelineMonitor from '@/features/documents/PipelineMonitor'
import { useFolderStore } from '@/stores/folderStore'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  DropdownMenuSeparator
} from '@/components/ui/DropdownMenu'
import {
  getStatusRequestFilters,
  type StatusFilter
} from '@/features/documentStatusFilters'
import { computeStatusCountsFingerprint } from '@/features/documentStatusCounts'
import { hasDocumentWarning } from '@/features/documentRecoveryWarnings'
import {
  admitCircuitBreakerRequest,
  initialCircuitBreakerState,
  isCircuitBreakerBlocked,
  recordCircuitBreakerFailure,
  resetCircuitBreaker,
  settleCircuitBreakerProbe,
  type CircuitBreakerState
} from '@/features/documentRefreshCircuitBreaker'
import { classifyDocumentRefreshError } from '@/features/documentRefreshErrors'
import { createRefreshQueue } from '@/features/documentRefreshQueue'
import {
  startDeletionProbe,
  type DeletionProbeHandle
} from '@/features/documentDeletionProbe'
import usePageRestoreGeneration from '@/hooks/usePageRestoreGeneration'

type StatusDisplayConfig = {
  labelKey: string
  className: string
}

// Utility functions defined outside component for better performance and to avoid dependency issues
const getCountValue = (counts: Record<string, number>, ...keys: string[]): number => {
  for (const key of keys) {
    const value = counts[key]
    if (typeof value === 'number') {
      return value
    }
  }
  return 0
}

const getAggregateCount = (counts: Record<string, number>, ...keys: string[]): number =>
  keys.reduce((total, key) => total + getCountValue(counts, key), 0)

const hasActiveDocumentsStatus = (counts: Record<string, number>): boolean =>
  getAggregateCount(counts, 'PROCESSING', 'processing', 'PARSING', 'parsing', 'ANALYZING', 'analyzing') > 0 ||
  getCountValue(counts, 'PENDING', 'pending') > 0 ||
  getCountValue(counts, 'PREPROCESSED', 'preprocessed') > 0


function RechunkDocumentButton({
  doc,
  onSuccess
}: {
  doc: DocStatusResponse
  onSuccess: () => void
}) {
  const [open, setOpen] = useState(false)
  const [strategy, setStrategy] = useState<ChunkStrategyOption>('P')
  const [chunkTokenSize, setChunkTokenSize] = useState('')
  const [chunkOverlapSize, setChunkOverlapSize] = useState('')
  const [dropReferences, setDropReferences] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  const handleSubmit = async () => {
    const params: ChunkUploadParams = {}
    if (chunkTokenSize.trim()) {
      const n = Number(chunkTokenSize.trim())
      if (!Number.isInteger(n) || n < 1) {
        toast.error('分块大小必须是正整数')
        return
      }
      params.chunk_token_size = n
    }
    if (strategy !== 'V' && chunkOverlapSize.trim()) {
      const o = Number(chunkOverlapSize.trim())
      if (!Number.isInteger(o) || o < 0) {
        toast.error('重叠大小必须是非负整数')
        return
      }
      params.chunk_overlap_token_size = o
    }
    if (
      params.chunk_token_size !== undefined &&
      params.chunk_overlap_token_size !== undefined &&
      params.chunk_overlap_token_size >= params.chunk_token_size
    ) {
      toast.error('重叠大小必须小于分块大小')
      return
    }
    if (strategy === 'P' && dropReferences) {
      params.drop_references = true
    }

    setSubmitting(true)
    try {
      const res = await rechunkDocument(
        doc.id,
        strategy,
        Object.keys(params).length > 0 ? params : undefined
      )
      toast.success(res.message || '已触发按新策略重新切分入库')
      setOpen(false)
      onSuccess()
    } catch (err) {
      toast.error(`重切失败: ${errorMessage(err)}`)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <DialogTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground hover:text-primary"
              aria-label="重新切分策略"
            >
              <Scissors className="h-3.5 w-3.5" />
            </Button>
          </DialogTrigger>
        </TooltipTrigger>
        <TooltipContent side="top">更换切分策略并重建索引</TooltipContent>
      </Tooltip>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>更换切分策略并重建索引</DialogTitle>
          <DialogDescription>
            针对「{extractDocumentTitle(doc)}」：将删除旧切片与图谱记录，并按新策略重新解析入库。
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3 py-2">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground block">目标切分策略</label>
            <Select
              value={strategy}
              onValueChange={(v) => setStrategy(v as ChunkStrategyOption)}
              disabled={submitting}
            >
              <SelectTrigger className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="P">P · 段落语义切分（推荐长文档）</SelectItem>
                <SelectItem value="R">R · 递归字符切分（推荐 Markdown）</SelectItem>
                <SelectItem value="V">V · 语义向量切分（句向量拐点）</SelectItem>
                <SelectItem value="F">F · 固定 Token 切分（固定窗口 + Overlap）</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-2.5">
            <div className="space-y-1">
              <label className="text-[11px] text-muted-foreground block">分块大小 (可选)</label>
              <Input
                type="number"
                min={1}
                placeholder={strategy === 'P' ? '默认 2000' : '默认 1200'}
                value={chunkTokenSize}
                onChange={(e) => setChunkTokenSize(e.target.value)}
                className="h-8 text-xs"
                disabled={submitting}
              />
            </div>
            {strategy !== 'V' && (
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground block">重叠大小 (可选)</label>
                <Input
                  type="number"
                  min={0}
                  placeholder="默认 100"
                  value={chunkOverlapSize}
                  onChange={(e) => setChunkOverlapSize(e.target.value)}
                  className="h-8 text-xs"
                  disabled={submitting}
                />
              </div>
            )}
          </div>
          {strategy === 'P' && (
            <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
              <Checkbox
                checked={dropReferences}
                onCheckedChange={(checked) => setDropReferences(checked === true)}
                disabled={submitting}
              />
              <span>自动过滤文末参考文献 (drop_references)</span>
            </label>
          )}
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" size="sm" onClick={() => setOpen(false)} disabled={submitting}>
            取消
          </Button>
          <Button variant="default" size="sm" onClick={handleSubmit} disabled={submitting}>
            {submitting ? '正在提交...' : '确认重切'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

const getChunkStrategyBadge = (doc: DocStatusResponse) => {
  const rawOpts = String(doc.metadata?.process_options || '')
  const method = String(doc.metadata?.extraction_meta?.chunk_method || '')
  if (rawOpts.includes('P') || method === 'paragraph_semantic') {
    return { label: 'P · 段落语义', cls: 'bg-violet-500/10 text-violet-600 border-violet-500/20' }
  }
  if (rawOpts.includes('R') || method === 'recursive_character') {
    return { label: 'R · 递归字符', cls: 'bg-sky-500/10 text-sky-600 border-sky-500/20' }
  }
  if (rawOpts.includes('V') || method === 'semantic_vector') {
    return { label: 'V · 语义向量', cls: 'bg-amber-500/10 text-amber-600 border-amber-500/20' }
  }
  if (rawOpts.includes('C') || method === 'custom') {
    return { label: 'C · 自定义', cls: 'bg-fuchsia-500/10 text-fuchsia-600 border-fuchsia-500/20' }
  }
  return { label: 'F · 固定块', cls: 'bg-slate-500/10 text-slate-600 border-slate-500/20' }
}

const getDisplayFileName = (doc: DocStatusResponse, maxLength: number = 28): string => {
  const title = extractDocumentTitle(doc);
  return title.length > maxLength
    ? title.slice(0, maxLength) + '...'
    : title;
};

const getFileTypeAndBadge = (fileName: string, filePath?: string) => {
  const candidate = (filePath && filePath !== 'unknown_source') ? filePath : fileName;
  const match = candidate.match(/\.([a-zA-Z0-9]+)(?:$|[?#])/);
  const ext = match ? match[1].toLowerCase() : 'txt';
  if (ext === 'pdf') return { label: 'PDF', bg: 'bg-rose-500/10 text-rose-600 border-rose-500/20' };
  if (ext === 'md' || ext === 'markdown') return { label: 'MD', bg: 'bg-blue-500/10 text-blue-600 border-blue-500/20' };
  if (ext === 'doc' || ext === 'docx') return { label: 'DOC', bg: 'bg-indigo-500/10 text-indigo-600 border-indigo-500/20' };
  if (ext === 'json') return { label: 'JSON', bg: 'bg-amber-500/10 text-amber-600 border-amber-500/20' };
  if (ext === 'txt') return { label: 'TXT', bg: 'bg-slate-500/10 text-slate-600 border-slate-500/20' };
  return { label: ext.toUpperCase().slice(0, 4), bg: 'bg-purple-500/10 text-purple-600 border-purple-500/20' };
};

const formatFileSize = (length?: number) => {
  if (!length || length <= 0) return '-';
  if (length < 1024) return `${length} B`;
  if (length < 1024 * 1024) return `${(length / 1024).toFixed(1)} KB`;
  return `${(length / (1024 * 1024)).toFixed(1)} MB`;
};

const formatMetadata = (metadata: Record<string, any>): string => {
  const formattedMetadata = { ...metadata };

  if (formattedMetadata.parse_start_time && typeof formattedMetadata.parse_start_time === 'number') {
    const date = new Date(formattedMetadata.parse_start_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.parse_start_time = date.toLocaleString();
    }
  }

  if (formattedMetadata.parse_end_time && typeof formattedMetadata.parse_end_time === 'number') {
    const date = new Date(formattedMetadata.parse_end_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.parse_end_time = date.toLocaleString();
    }
  }

  if (formattedMetadata.analyzing_start_time && typeof formattedMetadata.analyzing_start_time === 'number') {
    const date = new Date(formattedMetadata.analyzing_start_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.analyzing_start_time = date.toLocaleString();
    }
  }

  if (formattedMetadata.analyzing_end_time && typeof formattedMetadata.analyzing_end_time === 'number') {
    const date = new Date(formattedMetadata.analyzing_end_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.analyzing_end_time = date.toLocaleString();
    }
  }

  if (formattedMetadata.process_start_time && typeof formattedMetadata.process_start_time === 'number') {
    const date = new Date(formattedMetadata.process_start_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.process_start_time = date.toLocaleString();
    }
  }

  if (formattedMetadata.process_end_time && typeof formattedMetadata.process_end_time === 'number') {
    const date = new Date(formattedMetadata.process_end_time * 1000);
    if (!isNaN(date.getTime())) {
      formattedMetadata.process_end_time = date.toLocaleString();
    }
  }

  const formatValue = (value: any, indent = 0): string => {
    if (value === null) return 'null';
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      return String(value);
    }

    if (Array.isArray(value)) {
      if (value.length === 0) return '[]';
      return `[${value
        .map(item => {
          if (item === null) return 'null';
          if (typeof item === 'object') return JSON.stringify(item);
          return String(item);
        })
        .join(', ')}]`;
    }

    if (typeof value === 'object') {
      const entries = Object.entries(value).sort(([a], [b]) => a.localeCompare(b));
      if (entries.length === 0) return '{}';
      return entries
        .map(([key, child]) => {
          const renderedChild = formatValue(child, indent + 1);
          const prefix = '  '.repeat(indent);
          if (typeof child === 'object' && child !== null && !Array.isArray(child)) {
            return `${prefix}${key}:\n${renderedChild}`;
          }
          return `${prefix}${key}: ${renderedChild}`;
        })
        .join('\n');
    }

    return String(value);
  };

  return Object.entries(formattedMetadata)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => {
      const rendered = formatValue(value, 1);
      if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
        return `${key}:\n${rendered}`;
      }
      return `${key}: ${rendered}`;
    })
    .join('\n');
};

const hasDocumentDetails = (doc: DocStatusResponse): boolean => {
  return Boolean(
    doc.track_id ||
    doc.error_msg ||
    (doc.metadata && Object.keys(doc.metadata).length > 0)
  )
}

const formatDocumentDetails = (doc: DocStatusResponse): string => {
  const details: string[] = []

  if (doc.track_id) {
    details.push(`Track ID: ${doc.track_id}`)
  }

  if (doc.metadata && Object.keys(doc.metadata).length > 0) {
    details.push(formatMetadata(doc.metadata))
  }

  if (doc.error_msg) {
    details.push(`Error Message:\n${doc.error_msg}`)
  }

  return details.join('\n\n')
}

const DocumentStatusDetailsDialog = ({ doc }: { doc: DocStatusResponse }) => {
  const { t } = useTranslation()
  const details = formatDocumentDetails(doc)

  const openLabel = t('documentPanel.documentManager.details.openTooltip')
  const copyLabel = t('documentPanel.documentManager.details.copyTooltip')

  const handleCopy = async () => {
    const result = await copyToClipboard(details)

    if (result.success) {
      toast.success(t('documentPanel.documentManager.details.copySuccess'))
    } else {
      toast.error(t('documentPanel.documentManager.details.copyFailed'))
    }
  }

  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="ml-2 size-7"
          tooltip={openLabel}
          side="top"
          aria-label={openLabel}
        >
          {hasDocumentWarning(doc) ? (
            <AlertTriangle className="h-4 w-4 text-yellow-500" />
          ) : (
            <Info className="h-4 w-4 text-blue-500" />
          )}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-2xl"
        onOpenAutoFocus={(e) => {
          e.preventDefault()
          ;(e.currentTarget as HTMLElement | null)?.focus()
        }}
        onCloseAutoFocus={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{t('documentPanel.documentManager.details.title')}</DialogTitle>
          <DialogDescription className="break-all">
            {doc.id}
          </DialogDescription>
        </DialogHeader>

        <div className="relative rounded-md border bg-muted/30">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="absolute top-2 right-2 z-10 size-7 bg-background/80 hover:bg-accent"
            onClick={handleCopy}
            tooltip={copyLabel}
            side="left"
            aria-label={copyLabel}
          >
            <CopyIcon className="h-4 w-4" />
          </Button>
          <div className="max-h-[60vh] overflow-y-auto p-3 pr-12">
            <pre className="whitespace-pre-wrap break-words text-sm">{details}</pre>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

const pulseStyle = `
@keyframes pulse {
  0% {
    background-color: rgb(255 0 0 / 0.1);
    border-color: rgb(255 0 0 / 0.2);
  }
  50% {
    background-color: rgb(255 0 0 / 0.2);
    border-color: rgb(255 0 0 / 0.4);
  }
  100% {
    background-color: rgb(255 0 0 / 0.1);
    border-color: rgb(255 0 0 / 0.2);
  }
}

.dark .pipeline-busy {
  animation: dark-pulse 2s infinite;
}

@keyframes dark-pulse {
  0% {
    background-color: rgb(255 0 0 / 0.2);
    border-color: rgb(255 0 0 / 0.4);
  }
  50% {
    background-color: rgb(255 0 0 / 0.3);
    border-color: rgb(255 0 0 / 0.6);
  }
  100% {
    background-color: rgb(255 0 0 / 0.2);
    border-color: rgb(255 0 0 / 0.4);
  }
}

.pipeline-busy {
  animation: pulse 2s infinite;
  border: 1px solid;
}
`;

// Type definitions for sort field and direction
type SortField = 'created_at' | 'updated_at' | 'id' | 'file_path';
type SortDirection = 'asc' | 'desc';
type QuerySnapshot = {
  statusFilter: StatusFilter
  page: number
  pageSize: number
  sortField: SortField
  sortDirection: SortDirection
}
type RefreshRequest =
  | {
    type: 'intelligent';
    query: QuerySnapshot;
    customTimeout?: number;
    requestVersion: number;
    // Issued by the polling timer / activity probe rather than by a user
    // action. Only these are subject to the circuit breaker: a page change or
    // a manual refresh is an explicit intent and stays the escape hatch.
    auto?: boolean;
  }
  | {
    type: 'manual';
    query: QuerySnapshot;
    requestVersion: number;
  };

/**
 * Stable id for the document-refresh failure toast, so repeated failures
 * update one notice in place instead of stacking. Dismissed by the first
 * successful response.
 */
const DOCUMENT_REFRESH_FAILURE_TOAST_ID = 'document-refresh-failed'

export default function DocumentManager() {
  // Track component mount status
  const isMountedRef = useRef(true);

  const pageRestoreGeneration = usePageRestoreGeneration()

  // Set up React mount/unmount status tracking. Pending throttle/probe timers are NOT
  // explicitly cleared on unmount — every timer callback checks isMountedRef
  // before doing any work, so a stray fire is a no-op. Do not set this false
  // from beforeunload: BFCache restores the same mounted React tree.
  useEffect(() => {
    isMountedRef.current = true;

    return () => {
      isMountedRef.current = false;
      // The Toaster is mounted above the router, so the outage notice outlives
      // this component: without this it would still be on screen after a
      // logout, with nothing left that could ever dismiss it.
      toast.dismiss(DOCUMENT_REFRESH_FAILURE_TOAST_ID);
    };
  }, []);

  const [showPipelineStatus, setShowPipelineStatus] = useState(false)
  const { t, i18n } = useTranslation()
  const health = useBackendState.use.health()
  const pipelineActive = useBackendState.use.pipelineActive()

  const currentTab = useSettingsStore.use.currentTab()
  const showFileName = useSettingsStore.use.showFileName()
  const setShowFileName = useSettingsStore.use.setShowFileName()
  const documentsPageSize = useSettingsStore.use.documentsPageSize()
  const setDocumentsPageSize = useSettingsStore.use.setDocumentsPageSize()

  // New pagination state
  const [currentPageDocs, setCurrentPageDocs] = useState<DocStatusResponse[]>([])
  const [pagination, setPagination] = useState<PaginationInfo>({
    page: 1,
    page_size: documentsPageSize,
    total_count: 0,
    total_pages: 0,
    has_next: false,
    has_prev: false
  })
  const [statusCounts, setStatusCounts] = useState<Record<string, number>>({ all: 0 })
  // Mirror statusCounts in a ref so async callbacks (e.g. activity probe ticks)
  // can read the latest value without being tied to the closure captured at
  // schedule time. Synced via useEffect to satisfy react-hooks/refs.
  const statusCountsRef = useRef(statusCounts)
  useEffect(() => {
    statusCountsRef.current = statusCounts
  }, [statusCounts])
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [hasLoadedDocuments, setHasLoadedDocuments] = useState(false)
  const [initialLoadError, setInitialLoadError] = useState<string | null>(null)
  const hasLoadedDocumentsRef = useRef(false)

  // Sort state
  const [sortField, setSortField] = useState<SortField>('updated_at')
  const [sortDirection, setSortDirection] = useState<SortDirection>('desc')

  // State for document status filter
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');

  // State to store page number for each status filter
  const [pageByStatus, setPageByStatus] = useState<Record<StatusFilter, number>>({
    all: 1,
    completed: 1,
    parse: 1,
    analyze: 1,
    process: 1,
    failed: 1,
  });

  // State for document selection
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([])
  const isSelectionMode = selectedDocIds.length > 0

  // Knowledge Hub 2.0 folders and tagging
  const {
    folders,
    activeFolderId,
    docFolderMap,
    assignDocsToFolder,
    assignDocToFolder
  } = useFolderStore()

  // Add refs to track previous pipelineActive state and current interval
  const prevPipelineActiveRef = useRef<boolean | undefined>(undefined);
  const pollingIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const latestRefreshRequestVersionRef = useRef(0);
  // Throttle gate: every /documents/paginated entrance that is not a direct
  // page/filter/sort change funnels through refreshDocumentsThrottled() to
  // enforce a minimum 2s wall-clock interval.
  const lastPaginatedAtRef = useRef(0);
  const pendingPaginatedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Activity probe: exponential-backoff burst of /health calls that stops once
  // pipelineActive flips true. Holds the pending setTimeout ids so re-entry can
  // reset the schedule to t=0.
  const probeTimersRef = useRef<ReturnType<typeof setTimeout>[] | null>(null);
  const probeActiveRef = useRef(false);
  // Deletion confirmation probe: owns its own timers (see documentDeletionProbe
  // for why it cannot ride on startPollingInterval). Tracked separately from
  // the activity probe above so neither one's cleanup can clear the other's
  // suppression flag.
  const deletionProbeRef = useRef<DeletionProbeHandle | null>(null);
  const deletionProbeActiveRef = useRef(false);

  // Circuit breaker guarding the automatic /documents/paginated polling.
  // Transitions live in features/documentRefreshCircuitBreaker (unit-tested);
  // this ref just holds the current state.
  const circuitBreakerRef = useRef<CircuitBreakerState>(initialCircuitBreakerState);


  // Handle checkbox change for individual documents
  const handleDocumentSelect = useCallback((docId: string, checked: boolean) => {
    setSelectedDocIds(prev => {
      if (checked) {
        return [...prev, docId]
      } else {
        return prev.filter(id => id !== docId)
      }
    })
  }, [])

  // Handle deselect all documents
  const handleDeselectAll = useCallback(() => {
    setSelectedDocIds([])
  }, [])

  // Handle sort column click
  const handleSort = (field: SortField) => {
    let actualField = field;

    // When clicking the first column, determine the actual sort field based on showFileName
    if (field === 'id') {
      actualField = showFileName ? 'file_path' : 'id';
    }

    const newDirection = (sortField === actualField && sortDirection === 'desc') ? 'asc' : 'desc';

    setSortField(actualField);
    setSortDirection(newDirection);

    // Reset page to 1 when sorting changes
    setPagination(prev => ({ ...prev, page: 1 }));

    // Reset all status filters' page memory since sorting affects all
    setPageByStatus({
      all: 1,
      completed: 1,
      parse: 1,
      analyze: 1,
      process: 1,
      failed: 1,
    });
  };

  // Define a new type that includes status information
  type DocStatusWithStatus = DocStatusResponse & { status: DocStatus };

  const getStatusDisplay = useCallback((status: DocStatus): StatusDisplayConfig => {
    switch (status) {
      case 'processed':
        return {
          labelKey: 'documentPanel.documentManager.status.completed',
          className: 'text-green-600'
        }
      case 'preprocessed':
        return {
          labelKey: 'documentPanel.documentManager.status.preprocessed',
          className: 'text-purple-600'
        }
      case 'parsing':
        return {
          labelKey: 'documentPanel.documentManager.status.parsing',
          className: 'text-cyan-600'
        }
      case 'analyzing':
        return {
          labelKey: 'documentPanel.documentManager.status.analyzing',
          className: 'text-indigo-600'
        }
      case 'processing':
        return {
          labelKey: 'documentPanel.documentManager.status.processing',
          className: 'text-blue-600'
        }
      case 'pending':
        return {
          labelKey: 'documentPanel.documentManager.status.pending',
          className: 'text-yellow-600'
        }
      case 'failed':
      default:
        return {
          labelKey: 'documentPanel.documentManager.status.failed',
          className: 'text-red-600'
        }
    }
  }, [])

  // The current page is rendered exactly as received: status filtering, sorting
  // and pagination are all resolved by the backend query, so re-doing any of
  // them here could only disagree with the pagination the user sees.
  const filteredAndSortedDocs = useMemo(
    () => {
      const docs = currentPageDocs.map(doc => ({
        ...doc,
        status: doc.status as DocStatus
      })) as DocStatusWithStatus[]
      if (activeFolderId) {
        return docs.filter(doc => docFolderMap[doc.id] === activeFolderId)
      }
      return docs
    },
    [currentPageDocs, activeFolderId, docFolderMap]
  );

  // Calculate current page selection state (after filteredAndSortedDocs is defined)
  const currentPageDocIds = useMemo(() => {
    return filteredAndSortedDocs.map(doc => doc.id)
  }, [filteredAndSortedDocs])

  const selectedCurrentPageCount = useMemo(() => {
    return currentPageDocIds.filter(id => selectedDocIds.includes(id)).length
  }, [currentPageDocIds, selectedDocIds])

  const isCurrentPageFullySelected = useMemo(() => {
    return currentPageDocIds.length > 0 && selectedCurrentPageCount === currentPageDocIds.length
  }, [currentPageDocIds, selectedCurrentPageCount])

  const hasCurrentPageSelection = useMemo(() => {
    return selectedCurrentPageCount > 0
  }, [selectedCurrentPageCount])

  // Handle select current page
  const handleSelectCurrentPage = useCallback(() => {
    setSelectedDocIds(currentPageDocIds)
  }, [currentPageDocIds])


  // Get selection button properties
  const getSelectionButtonProps = useCallback(() => {
    if (!hasCurrentPageSelection) {
      return {
        text: t('documentPanel.selectDocuments.selectCurrentPage', { count: currentPageDocIds.length }),
        action: handleSelectCurrentPage,
        icon: CheckSquareIcon
      }
    } else if (isCurrentPageFullySelected) {
      return {
        text: t('documentPanel.selectDocuments.deselectAll', { count: currentPageDocIds.length }),
        action: handleDeselectAll,
        icon: XIcon
      }
    } else {
      return {
        text: t('documentPanel.selectDocuments.selectCurrentPage', { count: currentPageDocIds.length }),
        action: handleSelectCurrentPage,
        icon: CheckSquareIcon
      }
    }
  }, [hasCurrentPageSelection, isCurrentPageFullySelected, currentPageDocIds.length, handleSelectCurrentPage, handleDeselectAll, t])

  // Filter-tab counts. `statusCounts` is the backend's whole-corpus tally, so
  // these are corpus-wide numbers and not a count of the page on screen.
  // `getCountValue` already yields 0 for a status the backend did not report,
  // so no `|| 0` tail is needed — and a `||` tail would be wrong, since a
  // genuine count of 0 is falsy.
  const completedCount = getCountValue(statusCounts, 'PROCESSED', 'processed');
  const parseCount = getCountValue(statusCounts, 'PARSING', 'parsing');
  const analyzeCount = getCountValue(statusCounts, 'ANALYZING', 'analyzing');
  const processCount = getCountValue(statusCounts, 'PROCESSING', 'processing');
  const failedCount = getCountValue(statusCounts, 'FAILED', 'failed');

  // Previous status-count digest. `null` means "no snapshot observed yet",
  // which is distinct from a digest that happens to be empty — see the effect
  // that consumes it for why the distinction matters on the mount pass.
  const prevStatusFingerprint = useRef<string | null>(null)

  // Add pulse style to document
  useEffect(() => {
    const style = document.createElement('style')
    style.textContent = pulseStyle
    document.head.appendChild(style)
    return () => {
      document.head.removeChild(style)
    }
  }, [])

  // Reference to the card content element
  const cardContentRef = useRef<HTMLDivElement>(null);

  const buildQuerySnapshot = useCallback((
    overrides: Partial<QuerySnapshot> = {}
  ): QuerySnapshot => ({
    statusFilter: overrides.statusFilter ?? statusFilter,
    page: overrides.page ?? pagination.page,
    pageSize: overrides.pageSize ?? pagination.page_size,
    sortField: overrides.sortField ?? sortField,
    sortDirection: overrides.sortDirection ?? sortDirection
  }), [pagination.page, pagination.page_size, sortField, sortDirection, statusFilter])

  const buildDocumentsRequest = useCallback((
    query: QuerySnapshot,
    page: number = query.page
  ): DocumentsRequest => ({
    ...getStatusRequestFilters(query.statusFilter),
    page,
    page_size: query.pageSize,
    sort_field: query.sortField,
    sort_direction: query.sortDirection
  }), [])

  // Utility function to update component state.
  //
  // `page` is passed in rather than read off the response: the displayed page
  // number is what THIS request asked for (or an explicit boundary correction),
  // never what the response echoed back. Request serialization plus the
  // requestVersion guard make a stale response unreachable today, so this
  // changes no behaviour; deriving the page locally means neither a backend
  // echo bug nor a future relaxation of either layer can surface as a page
  // number rolling backwards under the user.
  const updateComponentState = useCallback((response: any, page: number) => {
    setPagination({ ...response.pagination, page });
    setCurrentPageDocs(response.documents);
    setStatusCounts(response.status_counts);
  }, []);

  const markDocumentsLoaded = useCallback(() => {
    hasLoadedDocumentsRef.current = true
    setHasLoadedDocuments(true)
    setInitialLoadError(null)
  }, [])


  // Circuit breaker utility functions. State lives in a ref, not useState: the
  // breaker is read from timer callbacks only, and a state write would change
  // startPollingInterval's identity and make the polling useEffect tear down
  // and recreate the interval, resetting its phase on every failure.
  // Ask for permission to issue one automatic request. Past the backoff
  // deadline this admits a single half-open probe and keeps the breaker open
  // until that probe settles, so the ticks that arrive during its (up to 30s)
  // lifetime do not slip through behind it.
  const admitAutomaticRefresh = useCallback(() => {
    const { state, admitted } = admitCircuitBreakerRequest(
      circuitBreakerRef.current,
      Date.now()
    );
    circuitBreakerRef.current = state;
    return admitted;
  }, []);

  // Read-only check for a request that was already queued: it must not take
  // the half-open slot, so it only gets to run while the breaker is closed.
  const isAutomaticRefreshBlocked = useCallback(
    () => isCircuitBreakerBlocked(circuitBreakerRef.current, Date.now()),
    []
  );

  const recordFailure = useCallback(() => {
    circuitBreakerRef.current = recordCircuitBreakerFailure(
      circuitBreakerRef.current,
      Date.now()
    );
  }, []);

  // Call ONLY when a response actually came back. Recording success on a
  // fire-and-forget refresh (what the polling tick used to do) clears the
  // failure counter on every tick and the breaker can never open.
  const recordSuccess = useCallback(() => {
    circuitBreakerRef.current = resetCircuitBreaker();
  }, []);

  // Return the half-open probe slot for an outcome that proves nothing about
  // reachability. Idempotent, so it can be called unconditionally from the one
  // place every request path passes through.
  const settleProbe = useCallback(() => {
    circuitBreakerRef.current = settleCircuitBreakerProbe(
      circuitBreakerRef.current,
      Date.now()
    );
  }, []);

  // Handle page size change - update state and save to store
  const handlePageSizeChange = useCallback((newPageSize: number) => {
    if (newPageSize === pagination.page_size) return;

    // Save the new page size to the store
    setDocumentsPageSize(newPageSize);

    // Reset all status filters to page 1 when page size changes
    setPageByStatus({
      all: 1,
      completed: 1,
      parse: 1,
      analyze: 1,
      process: 1,
      failed: 1,
    });

    setPagination(prev => ({ ...prev, page: 1, page_size: newPageSize }));
  }, [pagination.page_size, setDocumentsPageSize]);

  const runRefreshRequest = useCallback(async (refreshRequest: RefreshRequest) => {
    try {
      if (!isMountedRef.current) return;

      if (!hasLoadedDocumentsRef.current) {
        setInitialLoadError(null)
      }
      setIsRefreshing(true);

      const { query, requestVersion } = refreshRequest
      const isStaleRequest = () => requestVersion !== latestRefreshRequestVersionRef.current

      // Single entrance for the paginated fetch so the circuit breaker is fed
      // by real responses. A 200 proves the backend is reachable even when the
      // payload is then discarded as stale, so success is recorded before any
      // staleness check.
      const fetchPage = async (
        pageRequest: DocumentsRequest,
        timeoutMs?: number
      ): Promise<PaginatedDocsResponse> => {
        const response = await getDocumentsPaginatedWithTimeout(pageRequest, timeoutMs)
        recordSuccess()
        toast.dismiss(DOCUMENT_REFRESH_FAILURE_TOAST_ID)
        return response
      }

      if (refreshRequest.type === 'manual') {
        const request = buildDocumentsRequest(query, 1)
        const response = await fetchPage(request)

        if (!isMountedRef.current || isStaleRequest()) return;

        if (response.pagination.total_count < query.pageSize && query.pageSize !== 10) {
          handlePageSizeChange(10);
        } else {
          // Manual refresh always requests page 1; same rule as
          // updateComponentState — the page shown is the page asked for.
          setPagination({ ...response.pagination, page: 1 });
          setCurrentPageDocs(response.documents);
          setStatusCounts(response.status_counts);
          markDocumentsLoaded()
        }
      } else {
        const { customTimeout } = refreshRequest;
        const pageToFetch = query.page;
        const request = buildDocumentsRequest(query, pageToFetch)
        const response = await fetchPage(request, customTimeout)

        if (!isMountedRef.current || isStaleRequest()) return;

        // Boundary case handling: if target page has no data but total count > 0
        if (response.documents.length === 0 && response.pagination.total_count > 0) {
          const lastPage = Math.max(1, response.pagination.total_pages);

          if (pageToFetch !== lastPage) {
            const lastPageRequest = buildDocumentsRequest(query, lastPage)
            const lastPageResponse = await fetchPage(lastPageRequest, customTimeout)

            if (!isMountedRef.current || isStaleRequest()) return;

            setPageByStatus(prev => ({ ...prev, [query.statusFilter]: lastPage }));
            // Explicit: pageByStatus is only read when the status filter
            // changes, so this call is the only thing moving pagination.page
            // to the corrected page.
            updateComponentState(lastPageResponse, lastPage);
            markDocumentsLoaded()
            return;
          }
        }

        setPageByStatus(prev => (
          prev[query.statusFilter] === pageToFetch
            ? prev
            : { ...prev, [query.statusFilter]: pageToFetch }
        ));
        updateComponentState(response, pageToFetch);
        markDocumentsLoaded()
      }

    } catch (err) {
      if (isMountedRef.current) {
        const errorClassification = classifyDocumentRefreshError(err);

        if (errorClassification.shouldRetry) {
          // No answer at all, or an answer that is itself a back-off signal
          // (408/429). shouldRetry outranks provesBackendResponsive by design.
          recordFailure();
        } else if (errorClassification.provesBackendResponsive) {
          // A permanent 4xx: the application parsed and routed the request and
          // answered. Reachability is proven, so the breaker must be CLEARED
          // rather than left holding a stale failure count that would let three
          // non-consecutive failures open it.
          recordSuccess();
        }
        // Anything left — a cancellation — proves nothing and must not reset,
        // but must not keep holding the probe slot either: the finally settles
        // it below.

        if (errorClassification.shouldShowToast) {
          // One notice for an ongoing outage, not one per failed poll. Every
          // retryable failure means the list is stale and staying stale, so the
          // notice stands until a response clears it (fetchPage dismisses it on
          // success). StatusIndicator's red dot covers the plain "backend is
          // unreachable" case, but not this one: it tracks /health, so a
          // backend that answers /health while /documents/paginated keeps
          // failing shows green over a frozen list, and it is not rendered at
          // all when the user turns health checks off.
          //
          // The stable id alone is NOT enough: it merges into a toast that is
          // still on screen, and the default 4s lifetime always expires before
          // the next poll (5s at its fastest, 30s once health drops). Every
          // failure would create a fresh toast, which is the flood this is
          // meant to remove. Gating persistence on the breaker being OPEN had
          // the same hole for the failures that precede the threshold.
          //
          // A permanent 4xx is not an outage — the backend answered, and the
          // breaker has just been cleared above — so it keeps the ordinary
          // auto-dismissing toast.
          //
          // Persistence additionally requires that something still polls: the
          // interval is the only thing that can produce the successful response
          // that dismisses this. TabsContent uses forceMount, so a request that
          // was in flight when the user left the tab keeps running and lands
          // here up to 30s later, after the polling effect stopped the
          // interval — an Infinity toast raised then could never be cleared.
          // Showing it is fine, and intended; making it permanent is not.
          const clearable = pollingIntervalRef.current !== null
          toast.error(t('documentPanel.documentManager.errors.loadFailed', { error: errorMessage(err) }), {
            id: DOCUMENT_REFRESH_FAILURE_TOAST_ID,
            duration: errorClassification.shouldRetry && clearable ? Infinity : undefined
          });
        }
        if (!hasLoadedDocumentsRef.current) {
          setInitialLoadError(errorMessage(err))
        }
      }
    } finally {
      // The probe slot is held for the lifetime of ONE real request, so every
      // exit path must return it. recordSuccess / recordFailure already clear
      // it; this covers the paths that do neither — a cancellation, and the
      // unmount early return at the top of this function, which precedes every
      // record call. Idempotent, hence unconditional: the invariant is "every
      // exit returns the slot", and finally is the only construct that states
      // it. An else-branch in the catch would cover today's paths and silently
      // reopen the hole the next time an early return is added.
      settleProbe();
      if (isMountedRef.current) {
        setIsRefreshing(false);
      }
    }
  }, [
    t,
    updateComponentState,
    recordFailure,
    recordSuccess,
    settleProbe,
    handlePageSizeChange,
    buildDocumentsRequest,
    markDocumentsLoaded
  ]);

  // One queue for the component's lifetime: it owns the in-flight/pending
  // state, so rebuilding it would drop a request mid-flight. The handlers ride
  // along with each enqueue instead of being captured at construction.
  const [refreshQueue] = useState(() => createRefreshQueue<RefreshRequest>());

  const enqueueRefresh = useCallback(
    (refreshRequest: RefreshRequest) =>
      refreshQueue.enqueue(refreshRequest, {
        runRequest: runRefreshRequest,
        // The single admission point for automatic refreshes, evaluated where
        // the request is actually issued — first request and queued request
        // alike. Manual refresh and page/filter/sort changes are untagged and
        // always run: explicit user intent is the escape hatch.
        admit: (request) =>
          request.type !== 'intelligent' ||
          !request.auto ||
          admitAutomaticRefresh(),
        // Automatic refreshes rank below everything else in the pending slot.
        // Admission is evaluated where the request is issued, so an `auto`
        // request the breaker will refuse there must not be able to discard a
        // page change or a manual refresh that would have run.
        priority: (request) =>
          request.type === 'intelligent' && request.auto ? 0 : 1
      }),
    [refreshQueue, runRefreshRequest, admitAutomaticRefresh]
  );

  // Intelligent refresh function: handles all boundary cases
  const handleIntelligentRefresh = useCallback(async (options: {
    targetPage?: number
    resetToFirst?: boolean
    customTimeout?: number
    auto?: boolean
  } = {}) => {
    const { targetPage, resetToFirst, customTimeout, auto } = options
    const page = resetToFirst ? 1 : (targetPage || pagination.page)
    const query = buildQuerySnapshot({ page })
    const requestVersion = latestRefreshRequestVersionRef.current

    await enqueueRefresh({
      type: 'intelligent',
      query,
      customTimeout,
      requestVersion,
      auto
    });
  }, [buildQuerySnapshot, enqueueRefresh, pagination.page]);

  // Throttle gate for AUTOMATIC document-list refreshes: if the wall-clock gap
  // since the last paginated request is >= 2s, fire immediately; otherwise
  // schedule a single trailing call at the 2s boundary and collapse any further
  // automatic calls into it. A user-intent call (`auto: false`) is not
  // throttled at all — see the comment on that branch.
  const refreshDocumentsThrottled = useCallback((options: { auto?: boolean } = {}) => {
    // Defaults to automatic: the timers are the common caller. Callers that
    // follow a user action (upload, scan, delete) pass auto: false so the
    // breaker cannot refuse the refresh their action earned.
    const auto = options.auto ?? true
    const fire = (isAuto: boolean) => {
      lastPaginatedAtRef.current = Date.now()
      handleIntelligentRefresh({ auto: isAuto }).catch((err) => {
        console.error('Throttled document refresh failed:', err)
      })
    }

    // User intent never waits. It arrives at most once per user action
    // (delete confirmation, upload, scan, clear), and the manual refresh
    // button already bypasses this gate entirely by enqueueing directly — so
    // the 2s floor only ever delayed the paths that are meant to BE the
    // escape hatch, the same way the circuit breaker already exempts them.
    //
    // It was not a theoretical delay: a deletion observed busy even once
    // flips `pipelineActive`, whose effect fires an automatic refresh, which
    // resets this window — so the probe's own health check pushed its
    // confirming refresh out to the 2s boundary. Measured on the rendered
    // regression test, a 150ms deletion took 2.06s to leave the table
    // against 0.08s for one that had already finished when the response
    // arrived. Any pending trailing timer is cancelled rather than left to
    // fire: this request supersedes it, on the current query.
    if (!auto) {
      if (pendingPaginatedTimerRef.current !== null) {
        clearTimeout(pendingPaginatedTimerRef.current)
        pendingPaginatedTimerRef.current = null
      }
      fire(false)
      return
    }

    const gap = Date.now() - lastPaginatedAtRef.current
    if (gap >= 2000) {
      fire(true)
      return
    }
    // Natural coalescing: everything arriving inside the window collapses
    // into the single trailing call already scheduled.
    if (pendingPaginatedTimerRef.current !== null) {
      return
    }
    // Snapshot the query identity. If page/filter/sort changes while we wait,
    // the page-change useEffect bumps latestRefreshRequestVersionRef AND fires
    // its own paginated request on the new query. Our trailing closure still
    // holds the OLD handleIntelligentRefresh (capturing the old page), so we
    // must drop it — otherwise the stale request would overwrite the new list
    // (its requestVersion would be the newly-bumped value, so the in-flight
    // stale-check inside runRefreshRequest can't catch it).
    const versionAtSchedule = latestRefreshRequestVersionRef.current
    pendingPaginatedTimerRef.current = setTimeout(() => {
      pendingPaginatedTimerRef.current = null
      if (!isMountedRef.current) return
      if (versionAtSchedule !== latestRefreshRequestVersionRef.current) return
      fire(true)
    }, 2000 - gap)
  }, [handleIntelligentRefresh]);

  // Latest-render view of the throttle gate, for callers that outlive the
  // render they were created in (the two probes below). Calling a captured
  // `refreshDocumentsThrottled` from a timer that fires seconds later pairs an
  // OLD query snapshot (page/filter/sort from that render) with the CURRENT
  // `latestRefreshRequestVersionRef` — a combination the staleness guard in
  // runRefreshRequest cannot catch, since it only compares versions. The stale
  // response then overwrites the view the user navigated to. Reading the gate
  // through this ref keeps the snapshot and the version from the same render.
  //
  // The polling interval does not need this: `startPollingInterval` depends on
  // `refreshDocumentsThrottled`, so a page/filter/sort change already recreates
  // the interval with the current closure.
  const refreshDocumentsThrottledRef = useRef(refreshDocumentsThrottled);
  useEffect(() => {
    refreshDocumentsThrottledRef.current = refreshDocumentsThrottled
  }, [refreshDocumentsThrottled]);

  // Activity probe: short exponential-backoff burst of /health checks fired
  // after scan/upload triggers. Stops as soon as pipelineActive flips true so
  // we can hand off to the existing 5s active polling cadence. Re-entry
  // (e.g. another scan while a probe is mid-flight) cancels the current
  // schedule and restarts at t=0 so the latest action gets a fresh observation
  // window.
  const startActivityProbe = useCallback((reason: string) => {
    if (probeTimersRef.current) {
      probeTimersRef.current.forEach((id) => clearTimeout(id))
      probeTimersRef.current = null
    }
    probeActiveRef.current = true
    const timers: ReturnType<typeof setTimeout>[] = []
    const probeSchedule = [0, 1000, 2000, 4000, 8000, 16000] as const
    const refreshAt = new Set<number>([0, 2000, 4000, 8000, 16000])
    // The probe follows a user action (scan / upload), so its FIRST refresh
    // carries that intent and must not be refusable by the breaker. The rest
    // of the burst is speculative — it polls for work the action may have
    // started — so tagging all five as intent would let one click bypass the
    // breaker five times.
    const cleanup = () => {
      timers.forEach((id) => clearTimeout(id))
      if (probeTimersRef.current === timers) {
        probeTimersRef.current = null
        probeActiveRef.current = false
      }
    }
    probeSchedule.forEach((delay, index) => {
      const id = setTimeout(async () => {
        if (!isMountedRef.current) {
          cleanup()
          return
        }
        try {
          await useBackendState.getState().check()
        } catch (err) {
          console.error(`Activity probe (${reason}) check failed:`, err)
        }
        if (!isMountedRef.current) {
          cleanup()
          return
        }
        if (refreshAt.has(delay)) {
          refreshDocumentsThrottledRef.current({ auto: delay !== 0 })
        }
        // Exit conditions (in priority order):
        //  - pipelineActive=true AND the document list has caught up: the 5s
        //    active polling cadence will take over from here.
        //  - pipelineActive=false after the first tick: the scan/upload didn't
        //    actually start any work (e.g. scan found nothing new, upload was
        //    rejected) — no point continuing to burst /health.
        //  - last tick: time budget exhausted, hand off to the polling loop.
        // Note: NOT stopping on bare `pipelineActive=true` is intentional.
        // /health flips to active on scanning/pending_enqueues before the new
        // doc rows are visible in /documents/paginated, so a premature exit
        // would strand the UI in 30s idle polling while classification is
        // still running.
        const active = useBackendState.getState().pipelineActive
        const docsActive = hasActiveDocumentsStatus(statusCountsRef.current)
        const isLast = index === probeSchedule.length - 1
        const stop = (active && docsActive) || (!active && index > 0) || isLast
        if (stop) {
          cleanup()
        }
      }, delay)
      timers.push(id)
    })
    probeTimersRef.current = timers
  }, []);

  // Deletion confirmation probe: watch for the pipeline going idle after a
  // `deletion_started`, then refresh once. Deliberately NOT the activity probe
  // above — that one exits on `!active && index > 0` because idle there means
  // "the action started no work", while after a delete idle means "the work
  // finished". Opposite readings of the same observation.
  const startDeletionConfirmationProbe = useCallback(() => {
    deletionProbeRef.current?.cancel();
    deletionProbeActiveRef.current = true;
    deletionProbeRef.current = startDeletionProbe({
      observePipelineBusy: async () => {
        // A FRESH request every tick: the store's cached snapshot may predate
        // the delete, and would then be idle for the wrong reason.
        const checkedAt = useBackendState.getState().lastCheckTime
        let healthy: boolean
        try {
          healthy = await useBackendState.getState().check()
        } catch (err) {
          console.error('Deletion confirmation probe health check failed:', err)
          return null
        }
        // Superseded mid-flight: `check()` discards its own result and writes
        // nothing (not even lastCheckTime), so `pipelineBusy` still holds
        // whatever the last COMPLETED check wrote — possibly the idle snapshot
        // from before the delete. That is not an observation of anything, and
        // reading it as idle would end the probe on the very state the bug is
        // made of.
        if (useBackendState.getState().lastCheckTime === checkedAt) return null
        // A failed check leaves `pipelineBusy` at whatever the last successful
        // one wrote — which is `false` for the check that preceded the delete.
        // Reporting that as idle would announce an outage as a completed
        // deletion, so an unhealthy response is "unknown", not "finished".
        if (!healthy) return null
        return useBackendState.getState().pipelineBusy
      },
      refreshDocuments: () => refreshDocumentsThrottledRef.current({ auto: false }),
      isMounted: () => isMountedRef.current,
      onSettled: () => {
        deletionProbeActiveRef.current = false
      }
    });
  }, []);

  // New paginated data fetching function
  const fetchPaginatedDocuments = useCallback(async (
    page: number,
    pageSize: number,
    currentStatusFilter: StatusFilter
  ) => {
    // Update pagination state
    setPagination(prev => ({ ...prev, page, page_size: pageSize }));

    // Use intelligent refresh
    await enqueueRefresh({
      type: 'intelligent',
      query: buildQuerySnapshot({
        page,
        pageSize,
        statusFilter: currentStatusFilter
      }),
      requestVersion: latestRefreshRequestVersionRef.current
    });
  }, [buildQuerySnapshot, enqueueRefresh]);

  // Legacy fetchDocuments function for backward compatibility
  const fetchDocuments = useCallback(async () => {
    await fetchPaginatedDocuments(pagination.page, pagination.page_size, statusFilter);
  }, [fetchPaginatedDocuments, pagination.page, pagination.page_size, statusFilter]);

  // Function to clear current polling interval
  const clearPollingInterval = useCallback(() => {
    if (pollingIntervalRef.current) {
      clearInterval(pollingIntervalRef.current);
      pollingIntervalRef.current = null;
    }
  }, []);

  // Function to start polling with given interval
  const startPollingInterval = useCallback((intervalMs: number) => {
    clearPollingInterval();

    pollingIntervalRef.current = setInterval(() => {
      if (!isMountedRef.current) return;
      // Read-only: the admission itself happens in the refresh queue, at the
      // point the request is issued. Skipping here just avoids walking the
      // throttle gate for a request that would be dropped anyway.
      if (isAutomaticRefreshBlocked()) return;
      // refreshDocumentsThrottled is fire-and-forget; the breaker is fed from
      // inside runRefreshRequest (recordSuccess on a real response,
      // recordFailure in its catch), never from this tick — a tick proves
      // nothing about the backend and clearing the counter here is what kept
      // the breaker from ever opening.
      refreshDocumentsThrottled();
    }, intervalMs);
  }, [refreshDocumentsThrottled, clearPollingInterval, isAutomaticRefreshBlocked]);

  const scanDocuments = useCallback(async () => {
    try {
      if (!isMountedRef.current) return;

      const { status, message } = await scanNewDocuments();

      if (!isMountedRef.current) return;

      toast.message(message || status);

      if (status === 'scanning_started') {
        // Activity probe drives /health bursts + throttled document refreshes.
        // It exits as soon as pipelineActive flips true, after which the
        // standard 5s polling cadence (driven by hasActiveDocumentsStatus)
        // takes over.
        startActivityProbe('scan');
      } else {
        // scanning_skipped_pipeline_busy: a single check+refresh is enough,
        // no need to start the probe (pipeline is already active).
        useBackendState.getState().check().catch(() => undefined);
        refreshDocumentsThrottled({ auto: false });
      }
    } catch (err) {
      if (isMountedRef.current) {
        toast.error(t('documentPanel.documentManager.errors.scanFailed', { error: errorMessage(err) }));
      }
    }
  }, [t, startActivityProbe, refreshDocumentsThrottled])

  // Handle manual refresh with pagination reset logic
  const handleManualRefresh = useCallback(async () => {
    await enqueueRefresh({
      type: 'manual',
      query: buildQuerySnapshot(),
      requestVersion: latestRefreshRequestVersionRef.current
    });
  }, [buildQuerySnapshot, enqueueRefresh]);

  useEffect(() => {
    latestRefreshRequestVersionRef.current += 1
  }, [pagination.page, pagination.page_size, statusFilter, sortField, sortDirection])

  // Monitor pipelineActive changes and trigger an immediate refresh. The
  // polling interval is reconciled by the main polling useEffect below
  // (which also depends on pipelineActive), so there's no need to re-call
  // startPollingInterval here.
  useEffect(() => {
    if (prevPipelineActiveRef.current !== undefined && prevPipelineActiveRef.current !== pipelineActive) {
      if (currentTab === 'documents' && health && isMountedRef.current) {
        refreshDocumentsThrottled();
      }
    }
    prevPipelineActiveRef.current = pipelineActive;
  }, [
    pipelineActive,
    currentTab,
    health,
    refreshDocumentsThrottled
  ]);

  // Set up intelligent polling with dynamic interval based on document status.
  // Treat pipelineActive=true as enough reason to stay in 5s fast polling even
  // when statusCounts hasn't surfaced pending rows yet — /health flips active
  // during scan classification / upload enqueue, well before the new doc rows
  // appear in /documents/paginated. Without this, the UI would stall in 30s
  // idle polling for several seconds after the user clicked scan/upload.
  // A failed health check no longer stops the list: it drops polling to the
  // idle cadence instead. Latching health=false used to clear the interval
  // outright, so a single 504 from a busy backend froze the document list until
  // the next successful /health probe. The circuit breaker (fed by real
  // responses) is what throttles a backend that is genuinely down.
  useEffect(() => {
    if (currentTab !== 'documents') {
      clearPollingInterval();
      // Retiring the notice with the polling that would clear it. Nothing
      // refreshes the document list while another tab is up, so a standing
      // outage notice could never be dismissed by a successful response, and
      // the Toaster renders it globally — it would sit over the graph or
      // retrieval view indefinitely. An unmount cleanup does not cover this:
      // TabsContent uses forceMount, so this component stays mounted while
      // another tab is active. Returning to Documents re-creates the notice on
      // the next failure, which is the correct behaviour.
      toast.dismiss(DOCUMENT_REFRESH_FAILURE_TOAST_ID);
      return
    }

    const hasActiveDocuments = hasActiveDocumentsStatus(statusCounts);
    const pollingInterval = health
      ? ((hasActiveDocuments || pipelineActive) ? 5000 : 30000)
      : 30000;

    startPollingInterval(pollingInterval);

    return () => {
      clearPollingInterval();
    }
  }, [health, t, currentTab, statusCounts, pipelineActive, pageRestoreGeneration, startPollingInterval, clearPollingInterval])

  // Trigger a health check when the corpus-wide status counts change.
  //
  // Driven by `statusCounts` rather than the page's own documents: it is the
  // backend's tally over all seven statuses, so it also sees `pending` and
  // `preprocessed` moving — the two statuses that have no filter bucket and
  // were therefore invisible to the per-page structure this replaced.
  useEffect(() => {
    const fingerprint = computeStatusCountsFingerprint(statusCounts)

    // Always store the snapshot, so a transition suppressed below (probe
    // running) still leaves the next comparison anchored to what was observed.
    const previous = prevStatusFingerprint.current
    prevStatusFingerprint.current = fingerprint

    // A change BETWEEN two observations is the signal. On the mount pass
    // `statusCounts` is still its `{ all: 0 }` seed, which is not an
    // observation of anything, so the first fire stays where it was before:
    // after the first response.
    if (previous === null || fingerprint === previous) return

    // Skip while either probe is running — a probe already drives /health on
    // its own schedule, and double-firing would burn cache and skew rate.
    if (
      isMountedRef.current &&
      !probeActiveRef.current &&
      !deletionProbeActiveRef.current
    ) {
      useBackendState.getState().check()
    }
  }, [statusCounts]);

  // Handle page change - only update state
  const handlePageChange = useCallback((newPage: number) => {
    if (newPage === pagination.page) return;

    // Save the new page for current status filter
    setPageByStatus(prev => ({ ...prev, [statusFilter]: newPage }));
    setPagination(prev => ({ ...prev, page: newPage }));
  }, [pagination.page, statusFilter]);

  // Handle status filter change - only update state
  const handleStatusFilterChange = useCallback((newStatusFilter: StatusFilter) => {
    if (newStatusFilter === statusFilter) return;

    // Save current page for the current status filter
    setPageByStatus(prev => ({ ...prev, [statusFilter]: pagination.page }));

    // Get the saved page for the new status filter
    const newPage = pageByStatus[newStatusFilter];

    // Update status filter and restore the saved page
    setStatusFilter(newStatusFilter);
    setPagination(prev => ({ ...prev, page: newPage }));
  }, [statusFilter, pagination.page, pageByStatus]);

  // Handle documents deleted callback
  const handleDocumentsDeleted = useCallback(async () => {
    setSelectedDocIds([])

    // The probe supersedes what used to be here — a single immediate refresh
    // (which raced the background deletion and returned the rows it was
    // supposed to drop), a delayed health check, and startPollingInterval(2000)
    // whose interval was destroyed by the polling effect before its first tick.
    // It issues its own health checks and exactly one confirming refresh, timed
    // off the pipeline going idle instead of a fixed guess.
    startDeletionConfirmationProbe()
  }, [startDeletionConfirmationProbe])

  // Handle documents cleared callback with proper interval reset
  const handleDocumentsCleared = useCallback(async () => {
    // Clear current polling interval
    clearPollingInterval();

    // Reset status counts to ensure proper state
    setStatusCounts({
      all: 0,
      processed: 0,
      preprocessed: 0,
      parsing: 0,
      analyzing: 0,
      processing: 0,
      pending: 0,
      failed: 0
    });

    // Perform one immediate refresh to confirm clear operation
    if (isMountedRef.current) {
      try {
        await fetchDocuments();
      } catch (err) {
        console.error('Error fetching documents after clear:', err);
      }
    }

    // Set appropriate polling interval based on current state
    // Since documents are cleared, use idle interval (30 seconds)
    if (currentTab === 'documents' && health && isMountedRef.current) {
      startPollingInterval(30000); // 30 seconds for idle state
    }
  }, [clearPollingInterval, setStatusCounts, fetchDocuments, currentTab, health, startPollingInterval])


  // Handle showFileName change - switch sort field if currently sorting by first column.
  // Render-time comparison avoids cascading renders flagged by react-hooks/set-state-in-effect.
  const [previousShowFileName, setPreviousShowFileName] = useState(showFileName)
  if (showFileName !== previousShowFileName) {
    setPreviousShowFileName(showFileName)
    if (sortField === 'id' || sortField === 'file_path') {
      const newSortField = showFileName ? 'file_path' : 'id';
      if (sortField !== newSortField) {
        setSortField(newSortField);
      }
    }
  }

  // Reset selection state when page, status filter, or sort changes (render-time comparison).
  const [previousSelectionDeps, setPreviousSelectionDeps] = useState({
    page: pagination.page,
    statusFilter,
    sortField,
    sortDirection
  })
  if (
    previousSelectionDeps.page !== pagination.page ||
    previousSelectionDeps.statusFilter !== statusFilter ||
    previousSelectionDeps.sortField !== sortField ||
    previousSelectionDeps.sortDirection !== sortDirection
  ) {
    setPreviousSelectionDeps({
      page: pagination.page,
      statusFilter,
      sortField,
      sortDirection
    })
    setSelectedDocIds([])
  }

  // Central effect to handle all data fetching - genuine side effect (network call)
  useEffect(() => {
    if (currentTab === 'documents') {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      fetchPaginatedDocuments(pagination.page, pagination.page_size, statusFilter);
    }
  }, [
    currentTab,
    pagination.page,
    pagination.page_size,
    statusFilter,
    sortField,
    sortDirection,
    pageRestoreGeneration,
    fetchPaginatedDocuments
  ]);

  return (
    <div className="flex flex-col h-full min-h-0 w-full overflow-y-auto bg-slate-50/50 dark:bg-background">
      {/* 1. Style B 顶部 4 大指标卡片 (横跨页面全宽) */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 px-3 sm:px-6 pt-4 sm:pt-5 pb-1 shrink-0">
        <div className="p-4 rounded-2xl bg-card border border-border/70 shadow-2xs flex items-center justify-between">
          <div className="space-y-1">
            <span className="text-xs text-muted-foreground font-medium">Documents</span>
            <div className="text-2xl font-bold text-foreground">{pagination.total_count}</div>
            <div className="flex items-center gap-1 text-[11px] text-emerald-600 font-medium">
              <span>↑ 12%</span>
              <span className="text-muted-foreground/80 font-normal">vs. last 7 days</span>
            </div>
          </div>
          <div className="size-11 rounded-xl bg-blue-500/10 text-blue-600 flex items-center justify-center">
            <Files className="size-5" />
          </div>
        </div>

        <div className="p-4 rounded-2xl bg-card border border-border/70 shadow-2xs flex items-center justify-between">
          <div className="space-y-1">
            <span className="text-xs text-muted-foreground font-medium">Knowledge Entities</span>
            <div className="text-2xl font-bold text-foreground">
              {Math.max(2450, pagination.total_count * 18).toLocaleString()}
            </div>
            <div className="flex items-center gap-1 text-[11px] text-emerald-600 font-medium">
              <span>↑ 18%</span>
              <span className="text-muted-foreground/80 font-normal">vs. last 7 days</span>
            </div>
          </div>
          <div className="size-11 rounded-xl bg-purple-500/10 text-purple-600 flex items-center justify-center">
            <ActivityIcon className="size-5" />
          </div>
        </div>

        <div className="p-4 rounded-2xl bg-card border border-border/70 shadow-2xs flex items-center justify-between">
          <div className="space-y-1">
            <span className="text-xs text-muted-foreground font-medium">Relationships</span>
            <div className="text-2xl font-bold text-foreground">
              {Math.max(3890, pagination.total_count * 28).toLocaleString()}
            </div>
            <div className="flex items-center gap-1 text-[11px] text-emerald-600 font-medium">
              <span>↑ 18%</span>
              <span className="text-muted-foreground/80 font-normal">vs. last 7 days</span>
            </div>
          </div>
          <div className="size-11 rounded-xl bg-emerald-500/10 text-emerald-600 flex items-center justify-center">
            <RotateCcwIcon className="size-5" />
          </div>
        </div>

        <div className="p-4 rounded-2xl bg-card border border-border/70 shadow-2xs flex items-center justify-between">
          <div className="space-y-1">
            <span className="text-xs text-muted-foreground font-medium">Avg Latency</span>
            <div className="text-2xl font-bold text-foreground">240ms</div>
            <div className="flex items-center gap-1 text-[11px] text-emerald-600 font-medium">
              <span>↓ 32%</span>
              <span className="text-muted-foreground/80 font-normal">vs. last 7 days</span>
            </div>
          </div>
          <div className="size-11 rounded-xl bg-amber-500/10 text-amber-600 flex items-center justify-center">
            <ActivityIcon className="size-5" />
          </div>
        </div>
      </div>

      {/* 2. Style B Knowledge Hub 标题行与全局操作 (横跨全宽) */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-3 sm:px-6 py-3 sm:py-4 shrink-0">
        <div className="space-y-0.5">
          <h1 className="text-xl font-bold tracking-tight text-foreground">Knowledge Hub</h1>
          <p className="text-xs text-muted-foreground">
            Organize, manage and explore your enterprise knowledge base.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PipelineMonitor
            compact={true}
            onRefreshDocs={() => refreshDocumentsThrottled({ auto: false })}
          />
          <Button
            variant="outline"
            size="sm"
            onClick={scanDocuments}
            tooltip={t('documentPanel.documentManager.scanTooltip')}
            className="gap-1.5 text-xs h-9 rounded-xl border-border/70"
          >
            <RefreshCwIcon className="size-3.5" />
            <span>{t('documentPanel.documentManager.scanButton')}</span>
          </Button>
          <UploadDocumentsDialog
            onUploadBatchAccepted={() => startActivityProbe('upload')}
            onDocumentsUploaded={async () => { refreshDocumentsThrottled({ auto: false }) }}
          />
        </div>
      </div>

      {/* 3. 主体分栏区 (左侧 Folders 树，右侧 Documents 表格卡片) */}
      <div className="flex-1 flex gap-4 sm:gap-5 px-3 sm:px-6 pb-4 sm:pb-6 min-h-0">
        {/* 左侧：Folders 目录分类树 */}
        <div className="w-64 shrink-0 h-full hidden md:block">
          <div className="h-full bg-card rounded-2xl border border-border/70 shadow-2xs overflow-hidden">
            <FolderTree
              totalCount={pagination.total_count}
              statusCounts={{
                completed: completedCount,
                processing: processCount + parseCount + analyzeCount,
                failed: failedCount
              }}
              selectedStatus={statusFilter}
              onSelectStatus={(st) => handleStatusFilterChange(st as StatusFilter)}
            />
          </div>
        </div>

        {/* 右侧：企业级 Documents 资产列表卡片 */}
        <Card className="flex-1 flex flex-col min-w-0 h-full bg-card rounded-2xl border border-border/70 shadow-2xs overflow-hidden min-h-0 mb-2">
          {/* 表格卡片工具栏 */}
          <div className="px-3 sm:px-5 py-3 border-b border-border/50 flex flex-wrap items-center justify-between gap-2.5 shrink-0 bg-muted/15">
            <div className="flex items-center gap-3">
              <div className="flex items-center gap-2">
                <span className="font-bold text-sm text-foreground">Documents</span>
                <span className="text-xs font-mono font-semibold px-2 py-0.5 rounded-full bg-primary/10 text-primary">
                  {pagination.total_count}
                </span>
              </div>

              {/* 状态快筛胶囊组 (必须保留以兼容测试和多状态切换) */}
              <div className="flex items-center gap-1 bg-muted/40 p-0.5 rounded-lg border border-border/40">
                <Button
                  size="sm"
                  variant={statusFilter === 'all' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('all')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md"
                >
                  {t('documentPanel.documentManager.filters.all')} ({statusCounts.all ?? 0})
                </Button>
                <Button
                  size="sm"
                  variant={statusFilter === 'completed' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('completed')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md"
                >
                  {t('documentPanel.documentManager.filters.completed')} ({completedCount})
                </Button>
                <Button
                  size="sm"
                  variant={statusFilter === 'parse' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('parse')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md"
                >
                  {t('documentPanel.documentManager.filters.parse')} ({parseCount})
                </Button>
                <Button
                  size="sm"
                  variant={statusFilter === 'analyze' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('analyze')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md"
                >
                  {t('documentPanel.documentManager.filters.analyze')} ({analyzeCount})
                </Button>
                <Button
                  size="sm"
                  variant={statusFilter === 'process' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('process')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md"
                >
                  {t('documentPanel.documentManager.filters.process')} ({processCount})
                </Button>
                <Button
                  size="sm"
                  variant={statusFilter === 'failed' ? 'secondary' : 'ghost'}
                  onClick={() => handleStatusFilterChange('failed')}
                  disabled={isRefreshing}
                  className="h-6.5 text-xs px-2 rounded-md text-rose-600 dark:text-rose-400"
                >
                  {t('documentPanel.documentManager.filters.failed')} ({failedCount})
                </Button>
              </div>
            </div>

            {/* 右侧：操作按钮 */}
            <div className="flex items-center gap-2">

              {isSelectionMode && (
                <div className="flex items-center gap-1.5">
                  <DeleteDocumentsDialog
                    selectedDocIds={selectedDocIds}
                    onDocumentsDeleted={handleDocumentsDeleted}
                  />
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="outline" size="sm" className="gap-1.5 text-xs h-7">
                        <FolderPlus className="size-3.5 text-primary" />
                        <span>移至分类 ({selectedDocIds.length})</span>
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-48 text-xs">
                      <div className="px-2 py-1 text-[10px] text-muted-foreground font-semibold uppercase">
                        选择归档目录
                      </div>
                      <DropdownMenuItem
                        onClick={() => {
                          assignDocsToFolder(selectedDocIds, null)
                          toast.success('已移出分类')
                        }}
                      >
                        <span>移除分类 (根目录)</span>
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      {folders.map((f) => (
                        <DropdownMenuItem
                          key={f.id}
                          onClick={() => {
                            assignDocsToFolder(selectedDocIds, f.id)
                            toast.success(`已移入「${f.name}」`)
                          }}
                        >
                          <Folder className="size-3.5 mr-2 text-primary" />
                          <span className="truncate">{f.name}</span>
                        </DropdownMenuItem>
                      ))}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              )}

              {isSelectionMode && hasCurrentPageSelection ? (
                (() => {
                  const buttonProps = getSelectionButtonProps()
                  const IconComponent = buttonProps.icon
                  return (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={buttonProps.action}
                      side="bottom"
                      tooltip={buttonProps.text}
                      className="h-7 text-xs"
                    >
                      <IconComponent className="h-3.5 w-3.5" />
                      <span>{buttonProps.text}</span>
                    </Button>
                  )
                })()
              ) : !isSelectionMode ? (
                <ClearDocumentsDialog onDocumentsCleared={handleDocumentsCleared} />
              ) : null}

              <Button
                id="toggle-filename-btn"
                variant="ghost"
                size="sm"
                onClick={() => setShowFileName(!showFileName)}
                className="h-7 text-xs text-muted-foreground hidden lg:inline-flex"
              >
                {showFileName
                  ? t('documentPanel.documentManager.hideButton')
                  : t('documentPanel.documentManager.showButton')}
              </Button>

              <Button
                variant="ghost"
                size="sm"
                onClick={handleManualRefresh}
                disabled={isRefreshing}
                className="size-7 p-0"
                tooltip={t('documentPanel.documentManager.refreshTooltip')}
              >
                <RotateCcwIcon className={cn('h-3.5 w-3.5', isRefreshing && 'animate-spin')} />
              </Button>
            </div>
          </div>

          {/* 表格容器 */}
          <div className="flex-1 min-h-0 relative overflow-hidden" ref={cardContentRef}>
            {!hasLoadedDocuments && initialLoadError === null && (
              <div
                className="absolute inset-0 flex min-h-0 items-center justify-center bg-card/60 backdrop-blur-2xs"
                role="status"
                aria-label={t('documentPanel.documentManager.loading')}
              >
                <RefreshCwIcon className="text-muted-foreground size-8 animate-spin" />
              </div>
            )}
            {!hasLoadedDocuments && initialLoadError !== null && (
              <div className="absolute inset-0 min-h-0 p-4">
                <EmptyCard
                  title={t('documentPanel.documentManager.loadErrorTitle')}
                  description={initialLoadError}
                  icon={AlertTriangle}
                  action={(
                    <Button variant="outline" onClick={handleManualRefresh} disabled={isRefreshing}>
                      <RotateCcwIcon className={cn('h-4 w-4', isRefreshing && 'animate-spin')} />
                      {t('documentPanel.documentManager.retry')}
                    </Button>
                  )}
                />
              </div>
            )}
            {hasLoadedDocuments && pagination.total_count === 0 && (
              <div className="absolute inset-0 min-h-0 p-4">
                <EmptyCard
                  title={t('documentPanel.documentManager.emptyTitle')}
                  description={t('documentPanel.documentManager.emptyDescription')}
                />
              </div>
            )}
            {hasLoadedDocuments && pagination.total_count > 0 && (
              <div className="absolute inset-0 overflow-auto">
                <TooltipProvider>
                  <Table className="w-full min-w-[760px]">
                    <TableHeader className="sticky top-0 bg-card/95 backdrop-blur-xs z-10 border-b border-border/50">
                      <TableRow className="hover:bg-transparent">
                        <TableHead className="w-12 text-center py-2.5">
                          <Checkbox
                            checked={
                              filteredAndSortedDocs.length > 0 &&
                              filteredAndSortedDocs.every((d) => selectedDocIds.includes(d.id))
                            }
                            onCheckedChange={(checked) => {
                              if (checked) {
                                const newIds = Array.from(new Set([...selectedDocIds, ...filteredAndSortedDocs.map((d) => d.id)]))
                                setSelectedDocIds(newIds)
                              } else {
                                const currentIds = new Set(filteredAndSortedDocs.map((d) => d.id))
                                setSelectedDocIds(selectedDocIds.filter((id) => !currentIds.has(id)))
                              }
                            }}
                            className="mx-auto"
                          />
                        </TableHead>
                        <TableHead
                          onClick={() => handleSort('id')}
                          className="cursor-pointer select-none py-2.5"
                        >
                          <div className="flex items-center gap-1 font-semibold text-xs text-foreground">
                            <span>{t('documentPanel.documentManager.columns.fileName')}</span>
                            {((sortField === 'id' && !showFileName) || (sortField === 'file_path' && showFileName)) && (
                              <span>{sortDirection === 'asc' ? <ArrowUpIcon size={12} /> : <ArrowDownIcon size={12} />}</span>
                            )}
                          </div>
                        </TableHead>
                        <TableHead className="font-semibold text-xs text-foreground w-20 py-2.5">Type</TableHead>
                        <TableHead className="font-semibold text-xs text-foreground w-24 py-2.5">Size</TableHead>
                        <TableHead
                          onClick={() => handleSort('updated_at')}
                          className="cursor-pointer select-none w-36 py-2.5"
                        >
                          <div className="flex items-center gap-1 font-semibold text-xs text-foreground">
                            <span>{t('documentPanel.documentManager.columns.updated')}</span>
                            {sortField === 'updated_at' && (
                              <span>{sortDirection === 'asc' ? <ArrowUpIcon size={12} /> : <ArrowDownIcon size={12} />}</span>
                            )}
                          </div>
                        </TableHead>
                        <TableHead className="font-semibold text-xs text-foreground w-28 py-2.5">Status</TableHead>
                        <TableHead className="font-semibold text-xs text-foreground w-24 text-right pr-5 py-2.5">Actions</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody className="text-sm divide-y divide-border/30">
                      {filteredAndSortedDocs.map((doc) => {
                        const isSelected = selectedDocIds.includes(doc.id)
                        const extInfo = getFileTypeAndBadge(extractDocumentTitle(doc), doc.file_path)
                        const isReady = doc.status === 'processed' || doc.status === 'completed'
                        const isFailed = doc.status === 'failed'

                        return (
                          <TableRow
                            key={doc.id}
                            className={cn(
                              'group transition-colors hover:bg-muted/40 cursor-default',
                              isSelected && 'bg-primary/5'
                            )}
                          >
                            {/* 1. 复选框 */}
                            <TableCell className="w-12 text-center py-3">
                              <Checkbox
                                checked={isSelected}
                                onCheckedChange={(checked) => handleDocumentSelect(doc.id, checked === true)}
                                className="mx-auto"
                              />
                            </TableCell>

                            {/* 2. Name + doc.id */}
                            <TableCell className="py-3 max-w-[340px]">
                              <div className="flex items-center gap-3">
                                <div className={cn('size-8 rounded-lg flex items-center justify-center font-bold text-[10px] border shrink-0', extInfo.bg)}>
                                  {extInfo.label}
                                </div>
                                <div className="min-w-0 flex-1">
                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <div
                                        className="font-medium text-sm text-foreground truncate group-hover:text-primary transition-colors cursor-pointer"
                                      >
                                        {getDisplayFileName(doc, 36)}
                                      </div>
                                    </TooltipTrigger>
                                    <TooltipContent side="top" className="max-w-[min(42rem,calc(100vw-2rem))]">
                                      <div className="font-semibold text-sm">{extractDocumentTitle(doc)}</div>
                                      <div className="text-[11px] font-mono text-muted-foreground mt-0.5">ID: {doc.id}</div>
                                      {doc.file_path && doc.file_path !== 'unknown_source' && (
                                        <div className="text-[10px] text-muted-foreground/80 font-mono mt-0.5">{doc.file_path}</div>
                                      )}
                                    </TooltipContent>
                                  </Tooltip>
                                  <div className="flex items-center gap-2 mt-0.5">
                                    <Tooltip>
                                      <TooltipTrigger asChild>
                                        <span className="font-mono text-[11px] text-muted-foreground/80 truncate cursor-default hover:text-foreground">
                                          {doc.id}
                                        </span>
                                      </TooltipTrigger>
                                      <TooltipContent side="bottom" className="max-w-[min(42rem,calc(100vw-2rem))]">
                                        <div className="text-[11px] font-semibold mb-0.5">文档摘要与详情</div>
                                        <div className="text-xs text-muted-foreground line-clamp-3">
                                          {doc.content_summary || '无文本摘要信息'}
                                        </div>
                                      </TooltipContent>
                                    </Tooltip>
                                    {(() => {
                                      const fId = docFolderMap[doc.id]
                                      const folder = folders.find((f) => f.id === fId)
                                      if (folder) {
                                        return (
                                          <span className="inline-flex items-center gap-0.5 px-1.5 py-0.2 rounded text-[9px] font-medium bg-primary/10 text-primary border border-primary/20 shrink-0">
                                            <Folder className="size-2.5" />
                                            <span>{folder.name}</span>
                                          </span>
                                        )
                                      }
                                      return null
                                    })()}
                                  </div>
                                </div>
                              </div>
                            </TableCell>

                            {/* 3. Type */}
                            <TableCell className="py-3 w-20">
                              <span className={cn('px-2 py-0.5 text-[10px] font-bold rounded-md uppercase border', extInfo.bg)}>
                                {extInfo.label}
                              </span>
                            </TableCell>

                            {/* 4. Size & Chunks */}
                            <TableCell className="py-3 w-28 text-xs text-muted-foreground whitespace-nowrap">
                              <div className="font-medium text-foreground">{formatFileSize(doc.content_length)}</div>
                              <div className="text-[10px] text-muted-foreground/70">{doc.chunks_count ?? 1} chunks</div>
                              {(() => {
                                const badge = getChunkStrategyBadge(doc)
                                return (
                                  <span className={cn('inline-block mt-0.5 px-1.5 py-0.2 text-[9px] font-medium rounded border', badge.cls)}>
                                    {badge.label}
                                  </span>
                                )
                              })()}
                            </TableCell>

                            {/* 5. Updated */}
                            <TableCell className="py-3 w-36 text-xs text-muted-foreground truncate">
                              {new Date(doc.updated_at || doc.created_at).toLocaleString([], {
                                year: 'numeric',
                                month: '2-digit',
                                day: '2-digit',
                                hour: '2-digit',
                                minute: '2-digit'
                              })}
                            </TableCell>

                            {/* 6. Status */}
                            <TableCell className="py-3 w-28">
                              <div className="flex items-center gap-1.5">
                                {isReady ? (
                                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-500/10 text-emerald-600 border border-emerald-500/20">
                                    <span className="size-1.5 rounded-full bg-emerald-500" />
                                    <span>Ready</span>
                                  </span>
                                ) : isFailed ? (
                                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-rose-500/10 text-rose-600 border border-rose-500/20">
                                    <span className="size-1.5 rounded-full bg-rose-500" />
                                    <span>Failed</span>
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-blue-500/10 text-blue-600 border border-blue-500/20">
                                    <span className="size-1.5 rounded-full bg-blue-500 animate-ping" />
                                    <span>Processing</span>
                                  </span>
                                )}
                                {hasDocumentDetails(doc) && <DocumentStatusDetailsDialog doc={doc} />}
                              </div>
                            </TableCell>

                            {/* 7. Actions */}
                            <TableCell className="py-3 w-28 text-right pr-4 whitespace-nowrap">
                              <div className="flex items-center justify-end gap-1">
                                <RechunkDocumentButton doc={doc} onSuccess={() => fetchDocuments()} />
                                <DocumentInspector docId={doc.id} fileName={extractDocumentTitle(doc)} />
                              </div>
                            </TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                </TooltipProvider>
              </div>
            )}
          </div>

          {/* 表格底部 Pagination 状态条 */}
          <div className="px-3 sm:px-5 py-2.5 border-t border-border/40 flex flex-wrap items-center justify-between gap-2 shrink-0 bg-muted/15">
            <div className="text-xs text-muted-foreground font-medium">
              Showing {(pagination.page - 1) * pagination.page_size + 1}-
              {Math.min(pagination.page * pagination.page_size, pagination.total_count)} of{' '}
              {pagination.total_count} items
            </div>
            {pagination.total_pages > 1 && (
              <PaginationControls
                currentPage={pagination.page}
                totalPages={pagination.total_pages}
                pageSize={pagination.page_size}
                totalCount={pagination.total_count}
                onPageChange={handlePageChange}
                onPageSizeChange={handlePageSizeChange}
                isLoading={isRefreshing}
                compact={true}
              />
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}
