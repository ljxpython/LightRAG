import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Loader2,
  Play,
  RotateCcw,
  Send,
  Sparkles,
  Stethoscope,
  Wrench,
  X
} from 'lucide-react'
import {
  copyTextWithFallback,
  DiagnosisChatMessage,
  DiagnosisRecommendedParams,
  DiagnosisTargetContext,
  formatOptimizationPlanMarkdown,
  OptimizationPlanData,
  streamDiagnosisChat
} from '@/api/diagnosis'
import { cn } from '@/lib/utils'

interface EvaluationDiagnosisDrawerProps {
  isOpen: boolean
  context: DiagnosisTargetContext | null
  onClose: () => void
  onApplyRecommendedParams?: (
    params: DiagnosisRecommendedParams,
    context: DiagnosisTargetContext
  ) => void
}

const ROOT_CAUSE_LABELS: Record<string, string> = {
  infra_or_judge_issue: '基础设施 / 裁判异常',
  eval_artifact_issue: '考题 / 标准答案瑕疵',
  ingestion_data_gap: '入库切片 / 图谱缺失',
  retrieval_or_generation_gap: '检索重排 / 生成调优缺口'
}

export function DiagnosisOptimizationCard({
  plan,
  context,
  onApplyParams
}: {
  plan: OptimizationPlanData
  context: DiagnosisTargetContext | null
  onApplyParams?: (params: DiagnosisRecommendedParams, context: DiagnosisTargetContext) => void
}) {
  const [copied, setCopied] = useState(false)

  const handleCopy = async () => {
    const ok = await copyTextWithFallback(formatOptimizationPlanMarkdown(plan))
    if (ok) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    }
  }

  const rec = plan.recommended_params || {}
  const hasParams =
    rec.mode !== undefined ||
    rec.top_k !== undefined ||
    rec.chunk_top_k !== undefined ||
    rec.enable_rerank !== undefined ||
    rec.max_total_tokens !== undefined ||
    Boolean(rec.user_prompt)

  return (
    <div
      data-testid="diagnosis-optimization-card"
      className="mt-3 rounded-xl border border-indigo-500/35 bg-gradient-to-br from-indigo-50/70 via-white to-emerald-50/50 dark:from-indigo-950/30 dark:via-slate-900 dark:to-emerald-950/20 p-3.5 space-y-3 shadow-xs text-xs"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 flex-wrap">
            <Sparkles className="size-3.5 text-indigo-500 shrink-0" />
            <span className="font-bold text-slate-900 dark:text-slate-100">{plan.title}</span>
            <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-500/30">
              {ROOT_CAUSE_LABELS[plan.root_cause_layer] || plan.root_cause_layer}
            </span>
          </div>
          {plan.summary && (
            <p className="text-[11px] text-slate-600 dark:text-slate-300 leading-relaxed">
              {plan.summary}
            </p>
          )}
        </div>
      </div>

      {hasParams && (
        <div className="flex flex-wrap gap-1.5 bg-white/80 dark:bg-slate-950/60 p-2 rounded-lg border border-border/60">
          {rec.mode && (
            <span className="px-2 py-0.5 rounded bg-indigo-500/10 text-indigo-700 dark:text-indigo-300 font-mono text-[10px]">
              mode: {rec.mode}
            </span>
          )}
          {rec.top_k !== undefined && (
            <span className="px-2 py-0.5 rounded bg-blue-500/10 text-blue-700 dark:text-blue-300 font-mono text-[10px]">
              top_k: {rec.top_k}
            </span>
          )}
          {rec.chunk_top_k !== undefined && (
            <span className="px-2 py-0.5 rounded bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 font-mono text-[10px]">
              chunk_top_k: {rec.chunk_top_k}
            </span>
          )}
          {rec.enable_rerank !== undefined && (
            <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 font-mono text-[10px]">
              rerank: {String(rec.enable_rerank)}
            </span>
          )}
          {rec.max_total_tokens !== undefined && (
            <span className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-700 dark:text-amber-300 font-mono text-[10px]">
              max_tokens: {rec.max_total_tokens}
            </span>
          )}
          {rec.user_prompt && (
            <div className="w-full mt-1 text-[10px] font-mono text-slate-700 dark:text-slate-300 bg-muted/50 p-1.5 rounded">
              user_prompt: {rec.user_prompt}
            </div>
          )}
        </div>
      )}

      {plan.action_items.length > 0 && (
        <div className="space-y-1.5">
          {plan.action_items.map((item, idx) => (
            <div
              key={`${item.title}-${idx}`}
              className="p-2 rounded-lg bg-white/90 dark:bg-slate-950/60 border border-border/60 space-y-1"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-800 dark:text-slate-100">
                  {idx + 1}. {item.title}
                </span>
                <span className="text-[10px] font-mono text-muted-foreground">{item.target}</span>
              </div>
              {(item.before || item.after) && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[10px] font-mono">
                  {item.before && (
                    <div className="px-2 py-1 rounded bg-rose-500/10 text-rose-700 dark:text-rose-300 break-all">
                      Before: {item.before}
                    </div>
                  )}
                  {item.after && (
                    <div className="px-2 py-1 rounded bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 break-all">
                      After: {item.after}
                    </div>
                  )}
                </div>
              )}
              {item.rationale && (
                <p className="text-[11px] text-muted-foreground leading-relaxed">{item.rationale}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {plan.tradeoffs.length > 0 && (
        <div className="text-[11px] text-amber-700 dark:text-amber-300 bg-amber-500/10 rounded-lg p-2 space-y-0.5">
          <div className="font-semibold">Tradeoff 与副作用评估：</div>
          {plan.tradeoffs.map((t, i) => (
            <div key={i}>• {t}</div>
          ))}
        </div>
      )}

      <div className="flex items-center justify-end gap-2 pt-1 flex-wrap">
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-border/80 bg-white dark:bg-slate-900 hover:bg-muted text-[11px] font-medium cursor-pointer transition-colors"
        >
          {copied ? (
            <>
              <Check className="size-3 text-emerald-500" />
              <span className="text-emerald-600 dark:text-emerald-400">已复制 ✓</span>
            </>
          ) : (
            <>
              <Copy className="size-3" />
              <span>一键复制改造方案</span>
            </>
          )}
        </button>
        {onApplyParams && context && hasParams && (
          <button
            type="button"
            onClick={() => onApplyParams(rec, context)}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-semibold cursor-pointer transition-colors shadow-xs"
          >
            <Play className="size-3" />
            <span>应用参数重跑打擂</span>
          </button>
        )}
      </div>
    </div>
  )
}

export default function EvaluationDiagnosisDrawer({
  isOpen,
  context,
  onClose,
  onApplyRecommendedParams
}: EvaluationDiagnosisDrawerProps) {
  const [messages, setMessages] = useState<DiagnosisChatMessage[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({})
  const abortRef = useRef<AbortController | null>(null)
  const scrollRef = useRef<HTMLDivElement | null>(null)

  const contextKey = useMemo(() => {
    if (!context) return ''
    return `${context.task_id}:${context.mode || ''}:${context.test_number ?? ''}:${context.baseline_task_id || ''}:${context.baseline_mode || ''}`
  }, [context])

  useEffect(() => {
    if (!isOpen) {
      abortRef.current?.abort()
    }
  }, [isOpen])

  useEffect(() => {
    setMessages([])
    setInput('')
  }, [contextKey])

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [messages, streaming])

  if (!isOpen || !context) return null

  const quickPrompts = [
    {
      id: 'cluster',
      label: '🔍 全局失败聚类与归因',
      prompt: `请先对本场评测（task_id=${context.task_id}${context.mode ? `, mode=${context.mode}` : ''}）做全局失败聚类，加载对应调优指南，给出主要短板和可落地的参数调优方向。`
    },
    {
      id: 'case',
      label: '🔬 单题切片排序与 Trace 剖析',
      prompt: context.test_number
        ? `请深入剖析题号 #${context.test_number} 的检索切片排序、裁判扣分理由及 MLflow Trace 瀑布流，判断是检索重排问题还是入库/考题问题，并给出具体改法。`
        : '请先定位本场最差的失败用例，深入检查它的检索切片排序、裁判理由和 Trace 瀑布流，给出具体调优处方。'
    },
    {
      id: 'tuning',
      label: '⚙️ 模式 / Rerank / Top-K 调优',
      prompt: '请结合本场表现分析检索模式（mix/hybrid/naive）、top_k、chunk_top_k 与 enable_rerank 的最优配置和耗时 Tradeoff，并调用 emit_optimization_plan 输出调优处方卡。'
    },
    {
      id: 'pk',
      label: '⚖️ PK 版本退化与切片对比归因',
      prompt: context.baseline_task_id
        ? `请横向对比基线 ${context.baseline_task_id} (${context.baseline_mode || 'mix'}) 与对比组 ${context.task_id} (${context.mode || 'mix'})，找出退化用例和切片 Jaccard 差异，并输出调优建议卡。`
        : '请对比本场多模式成绩或该评测集近期历史打擂，找出分数波动或退化原因并给出优化方案。'
    }
  ]

  const sendQuestion = async (rawQuestion: string) => {
    const q = rawQuestion.trim()
    if (!q || streaming) return

    const historyForApi = messages
      .filter((m) => m.content.trim().length > 0)
      .map((m) => ({ role: m.role, content: m.content }))

    const userMsg: DiagnosisChatMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: q
    }
    const assistantId = `a-${Date.now()}`
    const assistantPlaceholder: DiagnosisChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      tools: []
    }

    setMessages((prev) => [...prev, userMsg, assistantPlaceholder])
    setInput('')
    setStreaming(true)

    const ctrl = new AbortController()
    abortRef.current = ctrl

    try {
      await streamDiagnosisChat(
        {
          context,
          messages: historyForApi,
          question: q
        },
        {
          onToolCall: (payload) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      tools: [...(m.tools || []), { name: payload.name, arguments: payload.arguments }]
                    }
                  : m
              )
            )
          },
          onToolResult: (payload) => {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantId) return m
                const nextTools = [...(m.tools || [])]
                for (let i = nextTools.length - 1; i >= 0; i--) {
                  if (nextTools[i].name === payload.name && nextTools[i].ok === undefined) {
                    nextTools[i] = { ...nextTools[i], ok: payload.ok, preview: payload.preview }
                    break
                  }
                }
                return { ...m, tools: nextTools }
              })
            )
          },
          onTextDelta: (delta) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: m.content + delta } : m))
            )
          },
          onOptimizationPlan: (plan) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, plan } : m))
            )
          },
          onError: (errMsg) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, error: errMsg } : m))
            )
          }
        },
        ctrl.signal
      )
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        const msg = err instanceof Error ? err.message : String(err)
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, error: msg } : m))
        )
      }
    } finally {
      setStreaming(false)
      abortRef.current = null
    }
  }

  return (
    <div
      data-testid="eval-diagnosis-drawer"
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/50 backdrop-blur-xs animate-in fade-in duration-150"
    >
      <div className="w-full max-w-2xl h-full bg-background border-l border-border shadow-2xl flex flex-col">
        {/* 头部与上下文穿透胶囊 */}
        <div className="px-5 py-3.5 border-b border-border/70 bg-muted/30 flex items-start justify-between gap-3 shrink-0">
          <div className="space-y-1.5 min-w-0">
            <div className="flex items-center gap-2">
              <div className="size-7 rounded-lg bg-indigo-600 text-white flex items-center justify-center shrink-0">
                <Stethoscope className="size-4" />
              </div>
              <h3 className="font-bold text-sm text-foreground truncate">
                AI 评测诊断与调优专家 · RAG Diagnosis
              </h3>
            </div>
            <div className="flex items-center gap-1.5 flex-wrap text-[10px] font-mono">
              <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-500/25">
                Run #{context.task_id.slice(-8)}
              </span>
              {context.mode && (
                <span className="px-2 py-0.5 rounded bg-purple-500/15 text-purple-700 dark:text-purple-300 border border-purple-500/25">
                  mode: {context.mode}
                </span>
              )}
              {context.test_number !== undefined && (
                <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/25">
                  用例 #{context.test_number}
                </span>
              )}
              {context.baseline_task_id && (
                <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
                  对比基线 #{context.baseline_task_id.slice(-8)} ({context.baseline_mode || 'mix'})
                </span>
              )}
            </div>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => {
                abortRef.current?.abort()
                setMessages([])
              }}
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
              title="清空当前对话"
            >
              <RotateCcw className="size-4" />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
              title="关闭抽屉"
            >
              <X className="size-4" />
            </button>
          </div>
        </div>

        {/* 快捷诊断脚手架 */}
        <div className="px-5 py-2.5 border-b border-border/50 bg-muted/10 flex flex-wrap gap-1.5 shrink-0">
          {quickPrompts.map((qp) => (
            <button
              key={qp.id}
              type="button"
              disabled={streaming}
              onClick={() => sendQuestion(qp.prompt)}
              className="px-2.5 py-1 rounded-full text-[11px] font-medium border border-indigo-500/25 bg-indigo-500/5 hover:bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 transition-colors cursor-pointer disabled:opacity-50"
            >
              {qp.label}
            </button>
          ))}
        </div>

        {/* 消息流水区 */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {messages.length === 0 && (
            <div className="rounded-xl border border-dashed border-border p-5 text-center space-y-2 text-xs text-muted-foreground">
              <Stethoscope className="size-7 mx-auto text-indigo-500/80" />
              <p className="font-semibold text-foreground">已自动挂载当前评测上下文，点击上方快捷指令或直接提问即可开始白盒诊断</p>
              <p className="text-[11px]">
                专家支持按需读取 6 篇 RAG 调优指南、清洗去重切片、核查入库图谱拓扑，并输出可一键回填重跑的参数处方卡。
              </p>
            </div>
          )}

          {messages.map((msg) => (
            <div
              key={msg.id}
              className={cn('flex flex-col gap-1.5', msg.role === 'user' ? 'items-end' : 'items-start')}
            >
              <div
                className={cn(
                  'max-w-[92%] rounded-xl px-3.5 py-2.5 text-xs leading-relaxed',
                  msg.role === 'user'
                    ? 'bg-indigo-600 text-white'
                    : 'bg-muted/40 border border-border/70 text-foreground w-full'
                )}
              >
                {msg.tools && msg.tools.length > 0 && (
                  <div className="mb-2 space-y-1">
                    {msg.tools.map((t, idx) => {
                      const tKey = `${msg.id}-${idx}`
                      const isExp = Boolean(expandedTools[tKey])
                      return (
                        <div key={tKey} className="rounded border border-border/60 bg-background/80 text-[10px] font-mono">
                          <button
                            type="button"
                            onClick={() => setExpandedTools((prev) => ({ ...prev, [tKey]: !prev[tKey] }))}
                            className="w-full px-2 py-1 flex items-center justify-between gap-2 text-left cursor-pointer hover:bg-muted/40"
                          >
                            <span className="flex items-center gap-1.5">
                              {t.ok === undefined ? (
                                <Loader2 className="size-3 animate-spin text-indigo-500" />
                              ) : (
                                <Wrench className={cn('size-3', t.ok ? 'text-emerald-500' : 'text-amber-500')} />
                              )}
                              <span className="font-semibold">{t.name}</span>
                            </span>
                            {isExp ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
                          </button>
                          {isExp && (
                            <div className="px-2 py-1.5 border-t border-border/50 text-muted-foreground whitespace-pre-wrap break-all">
                              {t.arguments ? `args: ${JSON.stringify(t.arguments)}\n` : ''}
                              {t.preview ? `result: ${t.preview}` : '执行中...'}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}

                {msg.content ? (
                  <div className="whitespace-pre-wrap break-words">{msg.content}</div>
                ) : (
                  msg.role === 'assistant' &&
                  !msg.error && (
                    <div className="flex items-center gap-1.5 text-muted-foreground">
                      <Loader2 className="size-3.5 animate-spin text-indigo-500" />
                      <span>正在取证与分析链路...</span>
                    </div>
                  )
                )}

                {msg.error && (
                  <div className="mt-2 p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 flex items-center gap-1.5">
                    <AlertTriangle className="size-3.5 shrink-0" />
                    <span>{msg.error}</span>
                  </div>
                )}

                {msg.plan && (
                  <DiagnosisOptimizationCard
                    plan={msg.plan}
                    context={context}
                    onApplyParams={onApplyRecommendedParams}
                  />
                )}
              </div>
            </div>
          ))}
        </div>

        {/* 底部输入框 */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            sendQuestion(input)
          }}
          className="p-4 border-t border-border/70 bg-muted/20 flex items-end gap-2 shrink-0"
        >
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                sendQuestion(input)
              }
            }}
            rows={2}
            placeholder="输入诊断问题，如：为什么 contextual_precision 偏低？如果开启 Rerank 会有啥 Tradeoff？"
            className="flex-1 resize-none rounded-lg border border-border bg-background px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500"
          />
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            className="h-9 px-3.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold flex items-center gap-1.5 cursor-pointer transition-colors shrink-0"
          >
            {streaming ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
            <span>发送</span>
          </button>
        </form>
      </div>
    </div>
  )
}
