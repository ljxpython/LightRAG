/**
 * Client & utilities for LightRAG Evaluation Diagnosis Agent (SSE streaming + Session History).
 */

export interface DiagnosisTargetContext {
  task_id: string
  mode?: string
  test_number?: number
  baseline_task_id?: string
  baseline_mode?: string
  project_id?: string
  dataset_name?: string
}

export interface DiagnosisRecommendedParams {
  mode?: string
  top_k?: number
  chunk_top_k?: number
  enable_rerank?: boolean
  max_total_tokens?: number
  user_prompt?: string
}

export interface DiagnosisActionItem {
  title: string
  target: string
  before: string
  after: string
  rationale: string
}

export interface OptimizationPlanData {
  title: string
  root_cause_layer: string
  summary: string
  recommended_params: DiagnosisRecommendedParams
  action_items: DiagnosisActionItem[]
  tradeoffs: string[]
  verification_steps: string[]
}

export interface ToolTraceStep {
  name: string
  arguments?: Record<string, unknown>
  ok?: boolean
  preview?: string
}

export interface DiagnosisChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  tools?: ToolTraceStep[]
  plan?: OptimizationPlanData
  error?: string
  budget_exhausted?: boolean
  created_at?: string
}

export type DiagnosisActiveStatus = 'running' | 'completed' | 'error'

export interface DiagnosisSessionSummary {
  session_id: string
  task_id: string
  mode: string
  test_number?: number | null
  baseline_task_id: string
  baseline_mode: string
  project_id: string
  dataset_name: string
  title: string
  message_count: number
  last_preview: string
  created_at: string
  updated_at: string
  active_status?: DiagnosisActiveStatus
}

export interface DiagnosisSessionDetail extends DiagnosisSessionSummary {
  messages: DiagnosisChatMessage[]
}

export interface DiagnosisStreamHandlers {
  onSession?: (sessionId: string) => void
  onToolCall?: (payload: { name: string; arguments: Record<string, unknown> }) => void
  onToolResult?: (payload: { name: string; ok: boolean; preview: string }) => void
  onTextDelta?: (content: string) => void
  onOptimizationPlan?: (plan: OptimizationPlanData) => void
  onError?: (message: string) => void
  onDone?: (meta: { tool_calls_used?: number; budget_exhausted?: boolean }) => void
}

function asStr(v: unknown, fallback = ''): string {
  if (typeof v === 'string') return v
  if (v === null || v === undefined) return fallback
  return String(v)
}

function asStrArray(v: unknown): string[] {
  if (!Array.isArray(v)) return []
  return v.map((x) => asStr(x).trim()).filter(Boolean)
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = typeof localStorage !== 'undefined' ? localStorage.getItem('LIGHTRAG-API-TOKEN') : null
  const headers: Record<string, string> = { ...extra }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  return headers
}

/**
 * Normalizes optimization plan payloads across English/Chinese or partial LLM keys.
 */
export function normalizeOptimizationPlan(raw: unknown): OptimizationPlanData {
  const obj = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const rawParams = (obj.recommended_params || obj['推荐参数'] || {}) as Record<string, unknown>

  const recParams: DiagnosisRecommendedParams = {}
  if (rawParams.mode || rawParams['检索模式']) {
    recParams.mode = asStr(rawParams.mode || rawParams['检索模式']).trim()
  }
  const tk = rawParams.top_k ?? rawParams['topK']
  if (typeof tk === 'number' && Number.isFinite(tk)) recParams.top_k = tk
  const ctk = rawParams.chunk_top_k ?? rawParams['chunkTopK']
  if (typeof ctk === 'number' && Number.isFinite(ctk)) recParams.chunk_top_k = ctk
  const er = rawParams.enable_rerank ?? rawParams['开启重排']
  if (typeof er === 'boolean') recParams.enable_rerank = er
  const mtt = rawParams.max_total_tokens
  if (typeof mtt === 'number' && Number.isFinite(mtt)) recParams.max_total_tokens = mtt
  if (rawParams.user_prompt || rawParams['附加提示词']) {
    recParams.user_prompt = asStr(rawParams.user_prompt || rawParams['附加提示词'])
  }

  const rawItems = Array.isArray(obj.action_items)
    ? obj.action_items
    : Array.isArray(obj['行动项'])
      ? obj['行动项']
      : []

  const actionItems: DiagnosisActionItem[] = rawItems.map((it) => {
    const item = (it && typeof it === 'object' ? it : {}) as Record<string, unknown>
    return {
      title: asStr(item.title || item['标题'] || item['措施'], '调优措施'),
      target: asStr(item.target || item['目标'] || item['维度'], 'retrieval_params'),
      before: asStr(item.before || item['修改前'] || item['现值']),
      after: asStr(item.after || item['修改后'] || item['建议值']),
      rationale: asStr(item.rationale || item['原因'] || item['依据'])
    }
  })

  return {
    title: asStr(obj.title || obj['标题'], 'LightRAG 评测调优处方'),
    root_cause_layer: asStr(obj.root_cause_layer || obj['根因层'], 'retrieval_or_generation_gap'),
    summary: asStr(obj.summary || obj['摘要'] || obj['结论']),
    recommended_params: recParams,
    action_items: actionItems,
    tradeoffs: asStrArray(obj.tradeoffs || obj['权衡'] || obj['风险']),
    verification_steps: asStrArray(obj.verification_steps || obj['验证步骤'] || obj['复测建议'])
  }
}

/**
 * Formats an OptimizationPlanData into readable markdown for clipboard copy.
 */
export function formatOptimizationPlanMarkdown(plan: OptimizationPlanData): string {
  const lines: string[] = [
    `## ${plan.title}`,
    `- 根因层: ${plan.root_cause_layer}`,
    `- 摘要: ${plan.summary}`,
    '',
    '### 推荐参数组合',
    '```json',
    JSON.stringify(plan.recommended_params, null, 2),
    '```',
    '',
    '### 具体改造项'
  ]
  plan.action_items.forEach((a, idx) => {
    lines.push(`${idx + 1}. **${a.title}** (${a.target})`)
    if (a.before) lines.push(`   - Before: ${a.before}`)
    if (a.after) lines.push(`   - After: ${a.after}`)
    if (a.rationale) lines.push(`   - 依据: ${a.rationale}`)
  })
  if (plan.tradeoffs.length > 0) {
    lines.push('', '### 权衡与风险 (Tradeoffs)')
    plan.tradeoffs.forEach((t) => lines.push(`- ${t}`))
  }
  if (plan.verification_steps.length > 0) {
    lines.push('', '### 验证步骤')
    plan.verification_steps.forEach((v) => lines.push(`- ${v}`))
  }
  return lines.join('\n')
}

/**
 * Clipboard copy helper supporting both HTTPS and plain HTTP environments.
 */
export async function copyTextWithFallback(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // fall through to textarea fallback
    }
  }
  if (typeof document === 'undefined') return false
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.left = '-9999px'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}

/**
 * Parses SSE text chunk buffer and dispatches complete frames.
 */
export function parseSseFrames(
  chunkBuffer: string,
  onFrame: (eventName: string, dataJson: string) => void
): string {
  const normalized = chunkBuffer.replace(/\r\n/g, '\n')
  const blocks = normalized.split('\n\n')
  const remainder = blocks.pop() ?? ''

  for (const block of blocks) {
    if (!block.trim()) continue
    let eventName = 'message'
    const dataLines: string[] = []
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim()
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim())
      }
    }
    if (dataLines.length > 0) {
      onFrame(eventName, dataLines.join('\n'))
    }
  }
  return remainder
}

export async function listDiagnosisSessions(
  taskId?: string,
  limit = 30
): Promise<DiagnosisSessionSummary[]> {
  const params = new URLSearchParams()
  if (taskId) params.set('task_id', taskId)
  params.set('limit', String(limit))
  const res = await fetch(`/ops/evaluation/diagnosis/sessions?${params.toString()}`, {
    headers: authHeaders()
  })
  if (!res.ok) return []
  const data = await res.json().catch(() => ({}))
  return Array.isArray(data.sessions) ? data.sessions : []
}

export async function getDiagnosisSession(sessionId: string): Promise<DiagnosisSessionDetail | null> {
  const res = await fetch(`/ops/evaluation/diagnosis/sessions/${encodeURIComponent(sessionId)}`, {
    headers: authHeaders()
  })
  if (!res.ok) return null
  const raw = await res.json().catch(() => null)
  if (!raw || !Array.isArray(raw.messages)) return null
  return {
    ...raw,
    messages: raw.messages.map((m: DiagnosisChatMessage) => ({
      ...m,
      plan: m.plan ? normalizeOptimizationPlan(m.plan) : undefined
    }))
  }
}

export async function deleteDiagnosisSession(sessionId: string): Promise<boolean> {
  const res = await fetch(`/ops/evaluation/diagnosis/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
    headers: authHeaders()
  })
  return res.ok
}

async function consumeDiagnosisSse(
  res: Response,
  handlers: DiagnosisStreamHandlers
): Promise<void> {
  if (!res.ok) {
    const errText = await res.text().catch(() => `HTTP ${res.status}`)
    throw new Error(errText || `诊断服务响应异常 (${res.status})`)
  }

  const reader = res.body?.getReader()
  if (!reader) {
    throw new Error('浏览器不支持流式响应读取')
  }

  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const dispatchFrame = (eventName: string, dataStr: string) => {
    try {
      const data = JSON.parse(dataStr)
      if (eventName === 'session' && data.session_id) {
        handlers.onSession?.(asStr(data.session_id))
      } else if (eventName === 'tool_call') {
        handlers.onToolCall?.(data)
      } else if (eventName === 'tool_result') {
        handlers.onToolResult?.(data)
      } else if (eventName === 'text_delta') {
        handlers.onTextDelta?.(asStr(data.content))
      } else if (eventName === 'optimization_plan') {
        handlers.onOptimizationPlan?.(normalizeOptimizationPlan(data.plan))
      } else if (eventName === 'error') {
        handlers.onError?.(asStr(data.message, '诊断推理异常'))
      } else if (eventName === 'done') {
        handlers.onDone?.(data)
      }
    } catch {
      // ignore malformed single frame
    }
  }

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    buffer = parseSseFrames(buffer, dispatchFrame)
  }
  if (buffer.trim()) {
    parseSseFrames(buffer + '\n\n', dispatchFrame)
  }
}

export async function streamDiagnosisChat(
  params: {
    session_id?: string
    context: DiagnosisTargetContext
    messages: Array<{ role: 'user' | 'assistant'; content: string; tools?: Array<{ name: string; ok?: boolean }> }>
    question: string
  },
  handlers: DiagnosisStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch('/ops/evaluation/diagnosis/chat', {
    method: 'POST',
    headers: authHeaders({
      'Content-Type': 'application/json',
      Accept: 'text/event-stream'
    }),
    body: JSON.stringify(params),
    signal
  })
  await consumeDiagnosisSse(res, handlers)
}

export async function streamDiagnosisSession(
  sessionId: string,
  handlers: DiagnosisStreamHandlers,
  signal?: AbortSignal,
  offset = 0
): Promise<void> {
  const res = await fetch(
    `/ops/evaluation/diagnosis/sessions/${encodeURIComponent(sessionId)}/stream?offset=${offset}`,
    {
      method: 'GET',
      headers: authHeaders({
        Accept: 'text/event-stream'
      }),
      signal
    }
  )
  await consumeDiagnosisSse(res, handlers)
}
