import { useState, useCallback, useEffect } from 'react'
import { FileRejection } from 'react-dropzone'
import Button from '@/components/ui/Button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogFooter
} from '@/components/ui/Dialog'
import FileUploader from '@/components/ui/FileUploader'
import { toast } from 'sonner'
import { supportedFileTypes } from '@/lib/constants'
import {
  deriveUploaderInputs,
  flattenAcceptExtensions,
  formatFileTypesLabel,
  normalizeSupportedFileTypes,
  type FileTypesState
} from '@/lib/fileTypes'
import { errorMessage } from '@/lib/utils'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from '@/components/ui/Select'
import Input from '@/components/ui/Input'
import Checkbox from '@/components/ui/Checkbox'
import {
  getSupportedFileTypes,
  uploadDocument,
  type ChunkStrategyOption,
  type ChunkUploadParams
} from '@/api/lightrag'

import { UploadIcon, Loader2, SlidersHorizontal, ChevronDown } from 'lucide-react'
import { useTranslation } from 'react-i18next'

interface UploadDocumentsDialogProps {
  onDocumentsUploaded?: () => Promise<void>
  /**
   * Fired once per batch as soon as the first file is accepted by the server.
   * Lets the parent start its activity probe as early as possible (rather
   * than waiting for the whole sequential batch to finish).
   */
  onUploadBatchAccepted?: () => void
}

export default function UploadDocumentsDialog({
  onDocumentsUploaded,
  onUploadBatchAccepted
}: UploadDocumentsDialogProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [selectedFiles, setSelectedFiles] = useState<File[]>([])
  const [isUploading, setIsUploading] = useState(false)
  const [progresses, setProgresses] = useState<Record<string, number>>({})
  const [fileErrors, setFileErrors] = useState<Record<string, string>>({})
  const [fileTypes, setFileTypes] = useState<FileTypesState>({ status: 'idle' })
  const [chunkStrategy, setChunkStrategy] = useState<ChunkStrategyOption>('auto')
  const [showChunkParams, setShowChunkParams] = useState(false)
  const [chunkTokenSize, setChunkTokenSize] = useState('')
  const [chunkOverlapSize, setChunkOverlapSize] = useState('')
  const [dropReferences, setDropReferences] = useState(false)

  // Fetch the live allowlist + engine capability matrix while the dialog is
  // open. `loading` is entered synchronously in onOpenChange (not here) so
  // the very first open render already has the uploader disabled.
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    getSupportedFileTypes(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        const data = normalizeSupportedFileTypes(res)
        setFileTypes(data ? { status: 'ready', data } : { status: 'fallback' })
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        // Old backend (404) or transient failure: fall back to the static
        // allowlist and let the server judge hinted filenames.
        console.warn('Failed to fetch supported file types:', errorMessage(err))
        setFileTypes({ status: 'fallback' })
      })
    return () => controller.abort()
  }, [open])

  const handleRejectedFiles = useCallback(
    (rejectedFiles: FileRejection[]) => {
      // Process rejected files and add them to fileErrors
      rejectedFiles.forEach(({ file, errors }) => {
        // Get the first error message
        let errorMsg = errors[0]?.message || t('documentPanel.uploadDocuments.fileUploader.fileRejected', { name: file.name })

        // Simplify error message for unsupported file types
        if (errorMsg.includes('file-invalid-type')) {
          errorMsg = t('documentPanel.uploadDocuments.fileUploader.unsupportedType')
        }

        // Set progress to 100% to display error message
        setProgresses((pre) => ({
          ...pre,
          [file.name]: 100
        }))

        // Add error message to fileErrors
        setFileErrors(prev => ({
          ...prev,
          [file.name]: errorMsg
        }))
      })
    },
    [setProgresses, setFileErrors, t]
  )

  const buildChunkingPayload = useCallback((): {
    payload?: { strategy: ChunkStrategyOption; params?: ChunkUploadParams }
    error?: string
  } => {
    if (chunkStrategy === 'auto') {
      return { payload: { strategy: 'auto' } }
    }
    const params: ChunkUploadParams = {}
    if (chunkTokenSize.trim()) {
      const n = Number(chunkTokenSize.trim())
      if (!Number.isInteger(n) || n < 1) {
        return { error: '分块大小 (chunk_token_size) 必须是正整数' }
      }
      params.chunk_token_size = n
    }
    if (chunkStrategy !== 'V' && chunkOverlapSize.trim()) {
      const o = Number(chunkOverlapSize.trim())
      if (!Number.isInteger(o) || o < 0) {
        return { error: '重叠大小 (chunk_overlap_token_size) 必须是非负整数' }
      }
      params.chunk_overlap_token_size = o
    }
    if (
      params.chunk_token_size !== undefined &&
      params.chunk_overlap_token_size !== undefined &&
      params.chunk_overlap_token_size >= params.chunk_token_size
    ) {
      return { error: '重叠大小必须小于分块大小 (overlap < chunk_token_size)' }
    }
    if (chunkStrategy === 'P' && dropReferences) {
      params.drop_references = true
    }
    return {
      payload: {
        strategy: chunkStrategy,
        params: Object.keys(params).length > 0 ? params : undefined
      }
    }
  }, [chunkStrategy, chunkTokenSize, chunkOverlapSize, dropReferences])

  const handleDocumentsUpload = useCallback(
    async (filesToUpload: File[]) => {
      const { payload: chunkingPayload, error: chunkError } = buildChunkingPayload()
      if (chunkError) {
        toast.error(chunkError)
        return
      }
      setIsUploading(true)
      let hasSuccessfulUpload = false

      // Only clear errors for files that are being uploaded, keep errors for rejected files
      setFileErrors(prev => {
        const newErrors = { ...prev };
        filesToUpload.forEach(file => {
          delete newErrors[file.name];
        });
        return newErrors;
      });

      // Show uploading toast
      const toastId = toast.loading(t('documentPanel.uploadDocuments.batch.uploading'))

      try {
        // Track errors locally to ensure we have the final state
        const uploadErrors: Record<string, string> = {}
        let batchProbeTriggered = false

        // Create a collator that supports Chinese sorting
        const collator = new Intl.Collator(['zh-CN', 'en'], {
          sensitivity: 'accent',  // consider basic characters, accents, and case
          numeric: true           // enable numeric sorting, e.g., "File 10" will be after "File 2"
        });
        const sortedFiles = [...filesToUpload].sort((a, b) =>
          collator.compare(a.name, b.name)
        );

        // Upload files in sequence, not parallel
        for (const file of sortedFiles) {
          try {
            // Initialize upload progress
            setProgresses((pre) => ({
              ...pre,
              [file.name]: 0
            }))

            const result = await uploadDocument(
              file,
              (percentCompleted: number) => {
                console.debug(t('documentPanel.uploadDocuments.single.uploading', { name: file.name, percent: percentCompleted }))
                setProgresses((pre) => ({
                  ...pre,
                  [file.name]: percentCompleted
                }))
              },
              chunkingPayload
            )

            if (result.status !== 'success') {
              uploadErrors[file.name] = result.message
              setFileErrors(prev => ({
                ...prev,
                [file.name]: result.message
              }))
            } else {
              // Mark that we had at least one successful upload
              hasSuccessfulUpload = true
              if (!batchProbeTriggered) {
                batchProbeTriggered = true
                onUploadBatchAccepted?.()
              }
            }
          } catch (err) {
            console.error(`Upload failed for ${file.name}:`, err)

            // Handle HTTP errors, including 400 errors
            let errorMsg = errorMessage(err)
            const duplicateFileMsg = t('documentPanel.uploadDocuments.fileUploader.duplicateFile')

            // If it's an axios error with response data, try to extract more detailed error info
            if (err && typeof err === 'object' && 'response' in err) {
              const axiosError = err as { response?: { status: number, data?: { detail?: string } } }
              const status = axiosError.response?.status
              const detail = axiosError.response?.data?.detail
              if (status === 409) {
                // Server now rejects same-name uploads with HTTP 409 instead of
                // returning a 200 ``status="duplicated"`` payload.  Map the most
                // common cases (existing record / file in INPUT dir) back to the
                // dedicated "duplicate file" UI affordance, and surface other
                // 409 reasons (pipeline busy / scanning) verbatim from the
                // server detail so users can tell why they were rejected.
                if (
                  typeof detail === 'string' &&
                  (/already contains/i.test(detail) || /Status:/i.test(detail))
                ) {
                  errorMsg = duplicateFileMsg
                } else {
                  errorMsg = detail || errorMsg
                }
              } else if (status === 400 || status === 413 || status === 429 || status === 503) {
                // 400 invalid request, 413 body/file too large, 429 pipeline at
                // capacity (MAX_PENDING_DOCUMENTS — the detail carries how many
                // documents are active, how many were requested, the capacity and
                // a retry hint), 503 document storage unavailable. Each detail is
                // written to be shown to a user verbatim.
                errorMsg = detail || errorMsg
              }

              // Set progress to 100% to display error message
              setProgresses((pre) => ({
                ...pre,
                [file.name]: 100
              }))
            }

            // Record error message in both local tracking and state
            uploadErrors[file.name] = errorMsg
            setFileErrors(prev => ({
              ...prev,
              [file.name]: errorMsg
            }))
          }
        }

        // Check if any files failed to upload using our local tracking
        const hasErrors = Object.keys(uploadErrors).length > 0

        // Update toast status
        if (hasErrors) {
          toast.error(t('documentPanel.uploadDocuments.batch.error'), { id: toastId })
        } else {
          toast.success(t('documentPanel.uploadDocuments.batch.success'), { id: toastId })
        }

        // Only update if at least one file was uploaded successfully
        if (hasSuccessfulUpload) {
          // Refresh document list
          if (onDocumentsUploaded) {
            onDocumentsUploaded().catch(err => {
              console.error('Error refreshing documents:', err)
            })
          }
          if (!hasErrors) {
            setSelectedFiles([])
            setChunkStrategy('auto')
            setShowChunkParams(false)
            setChunkTokenSize('')
            setChunkOverlapSize('')
            setDropReferences(false)
            setOpen(false)
          }
        }
      } catch (err) {
        console.error('Unexpected error during upload:', err)
        toast.error(t('documentPanel.uploadDocuments.generalError', { error: errorMessage(err) }), { id: toastId })
      } finally {
        setIsUploading(false)
      }
    },
    [setIsUploading, setProgresses, setFileErrors, t, onDocumentsUploaded, onUploadBatchAccepted, buildChunkingPayload]
  )

  const uploaderInputs = deriveUploaderInputs(fileTypes)
  const validFiles = selectedFiles.filter(
    (file) => !('rejected' in file && (file as any).rejected)
  )
  const validFilesCount = validFiles.length

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (isUploading) {
          return
        }
        if (nextOpen) {
          // Enter loading synchronously so the first open render already has
          // the uploader disabled — no window where a hinted file could start
          // uploading before the capability matrix arrives.
          setFileTypes({ status: 'loading' })
        } else {
          setSelectedFiles([])
          setProgresses({})
          setFileErrors({})
          setFileTypes({ status: 'idle' })
          setChunkStrategy('auto')
          setShowChunkParams(false)
          setChunkTokenSize('')
          setChunkOverlapSize('')
          setDropReferences(false)
        }
        setOpen(nextOpen)
      }}
    >
      <DialogTrigger asChild>
        <Button variant="default" side="bottom" tooltip={t('documentPanel.uploadDocuments.tooltip')} size="sm">
          <UploadIcon /> {t('documentPanel.uploadDocuments.button')}
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-xl" onCloseAutoFocus={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle>{t('documentPanel.uploadDocuments.title')}</DialogTitle>
          <DialogDescription>
            {t('documentPanel.uploadDocuments.description')}
          </DialogDescription>
        </DialogHeader>
        <div className="rounded-lg border border-border/60 bg-muted/20 p-3 space-y-2.5">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2 min-w-0">
              <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              <span className="text-xs font-medium text-foreground shrink-0">切分策略</span>
              <Select
                value={chunkStrategy}
                onValueChange={(v) => setChunkStrategy(v as ChunkStrategyOption)}
                disabled={isUploading}
              >
                <SelectTrigger className="h-8 text-xs w-[270px]">
                  <SelectValue placeholder="选择切分策略" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">自动按格式路由（推荐 · PDF/Word→P · MD→R · TXT→F）</SelectItem>
                  <SelectItem value="P">P · 段落语义切分（保留完整段落边界）</SelectItem>
                  <SelectItem value="R">R · 递归字符切分（按标题/段落分隔符降级）</SelectItem>
                  <SelectItem value="V">V · 语义向量切分（按句向量相似度拐点）</SelectItem>
                  <SelectItem value="F">F · 固定 Token 切分（固定窗口 + Overlap）</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {chunkStrategy !== 'auto' && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs text-muted-foreground"
                onClick={() => setShowChunkParams((prev) => !prev)}
                disabled={isUploading}
              >
                <span>高级参数</span>
                <ChevronDown className={`h-3.5 w-3.5 ml-1 transition-transform ${showChunkParams ? 'rotate-180' : ''}`} />
              </Button>
            )}
          </div>
          {chunkStrategy !== 'auto' && showChunkParams && (
            <div className="grid grid-cols-2 gap-2.5 pt-2 border-t border-border/50">
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground block">
                  分块 Token 上限 (chunk_token_size)
                </label>
                <Input
                  type="number"
                  min={1}
                  placeholder={chunkStrategy === 'P' ? '默认 2000' : '默认 1200'}
                  value={chunkTokenSize}
                  onChange={(e) => setChunkTokenSize(e.target.value)}
                  className="h-8 text-xs"
                  disabled={isUploading}
                />
              </div>
              {chunkStrategy !== 'V' ? (
                <div className="space-y-1">
                  <label className="text-[11px] text-muted-foreground block">
                    重叠 Token (chunk_overlap_token_size)
                  </label>
                  <Input
                    type="number"
                    min={0}
                    placeholder="默认 100"
                    value={chunkOverlapSize}
                    onChange={(e) => setChunkOverlapSize(e.target.value)}
                    className="h-8 text-xs"
                    disabled={isUploading}
                  />
                </div>
              ) : (
                <div className="flex items-end pb-1.5 text-[11px] text-muted-foreground">
                  语义向量切分按句向量拐点切分，不使用 Overlap
                </div>
              )}
              {chunkStrategy === 'P' && (
                <label className="col-span-2 flex items-center gap-2 text-xs text-muted-foreground pt-0.5 cursor-pointer">
                  <Checkbox
                    checked={dropReferences}
                    onCheckedChange={(checked) => setDropReferences(checked === true)}
                    disabled={isUploading}
                  />
                  <span>自动过滤文末参考文献区块 (drop_references)</span>
                </label>
              )}
            </div>
          )}
        </div>
        <FileUploader
          value={selectedFiles}
          onValueChange={setSelectedFiles}
          autoUpload={false}
          maxFileCount={Infinity}
          maxSize={200 * 1024 * 1024}
          description={t('documentPanel.uploadDocuments.fileTypes', {
            types: formatFileTypesLabel(
              uploaderInputs.acceptedExtensions ?? flattenAcceptExtensions(supportedFileTypes)
            )
          })}
          onUpload={handleDocumentsUpload}
          onReject={handleRejectedFiles}
          progresses={progresses}
          fileErrors={fileErrors}
          disabled={isUploading || uploaderInputs.disabled}
          acceptedExtensions={uploaderInputs.acceptedExtensions}
          engineCapabilities={uploaderInputs.engineCapabilities}
        />
        <DialogFooter className="flex items-center justify-between gap-3 pt-3 border-t border-border/60 sm:justify-between">
          <div className="text-xs text-muted-foreground">
            {validFilesCount > 0 ? (
              <span>
                已就绪 <strong className="text-foreground font-semibold">{validFilesCount}</strong> 个文件待上传
              </span>
            ) : (
              <span>拖拽或点击选择文件后点击确定</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                setSelectedFiles([])
                setProgresses({})
                setFileErrors({})
                setOpen(false)
              }}
              disabled={isUploading}
            >
              {t('common.cancel')}
            </Button>
            <Button
              type="button"
              variant="default"
              size="sm"
              onClick={() => handleDocumentsUpload(validFiles)}
              disabled={isUploading || validFilesCount === 0}
              className="min-w-[100px]"
            >
              {isUploading ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />
                  <span>{t('documentPanel.uploadDocuments.batch.uploading')}</span>
                </>
              ) : (
                <>
                  <UploadIcon className="h-3.5 w-3.5 mr-1.5" />
                  <span>{validFilesCount > 0 ? `确定上传 (${validFilesCount})` : '确定上传'}</span>
                </>
              )}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
