/// <reference types="bun" />
import { afterEach, beforeEach, describe, expect, spyOn, test } from 'bun:test'
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'

import {
  formatOptimizationPlanMarkdown,
  normalizeOptimizationPlan,
  parseSseFrames
} from '@/api/diagnosis'
import EvaluationDiagnosisDrawer, {
  DiagnosisMarkdownContent,
  DiagnosisOptimizationCard
} from './EvaluationDiagnosisDrawer'

let fetchImpl: typeof fetch = (async () =>
  new Response(JSON.stringify({ sessions: [] }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' }
  })) as unknown as typeof fetch

function stubFetch(fn: typeof fetch) {
  fetchImpl = fn
}

let fetchSpy: ReturnType<typeof spyOn> | null = null
let winFetchSpy: ReturnType<typeof spyOn> | null = null

beforeEach(() => {
  fetchImpl = (async () =>
    new Response(JSON.stringify({ sessions: [] }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' }
    })) as unknown as typeof fetch
  fetchSpy = spyOn(globalThis, 'fetch').mockImplementation((...args: Parameters<typeof fetch>) => fetchImpl(...args))
  if (window.fetch !== globalThis.fetch) {
    winFetchSpy = spyOn(window, 'fetch').mockImplementation((...args: Parameters<typeof fetch>) => fetchImpl(...args))
  }
})

afterEach(() => {
  fetchSpy?.mockRestore()
  winFetchSpy?.mockRestore()
  fetchSpy = null
  winFetchSpy = null
  cleanup()
})

describe('EvaluationDiagnosisDrawer & diagnosis utilities', () => {
  test('normalizes Chinese/mixed keys in optimization plan without blank fields', () => {
    const plan = normalizeOptimizationPlan({
      标题: '开启精排修复排序噪声',
      根因层: 'retrieval_or_generation_gap',
      摘要: '前排命中无关切片',
      推荐参数: { 检索模式: 'mix', topK: 20, 开启重排: true },
      行动项: [
        { 标题: '打开 Rerank', 目标: 'rerank', 修改前: 'false', 修改后: 'true', 原因: '压制噪声切片' }
      ],
      权衡: ['耗时增加约 0.3s'],
      验证步骤: ['重跑 benchmark 验证 contextual_precision']
    })

    expect(plan.title).toBe('开启精排修复排序噪声')
    expect(plan.recommended_params.mode).toBe('mix')
    expect(plan.recommended_params.top_k).toBe(20)
    expect(plan.recommended_params.enable_rerank).toBe(true)
    expect(plan.action_items).toHaveLength(1)
    expect(plan.action_items[0].after).toBe('true')
    const md = formatOptimizationPlanMarkdown(plan)
    expect(md).toContain('开启精排修复排序噪声')
    expect(md).toContain('"enable_rerank": true')
  })

  test('parses SSE session, tool_call, and text_delta frames cleanly', () => {
    const events: Array<{ ev: string; data: string }> = []
    let buf = 'event: session\ndata: {"session_id":"diag_123"}\n\nevent: text_'
    buf = parseSseFrames(buf, (ev, data) => events.push({ ev, data }))
    buf += 'delta\ndata: {"content":"诊断完成"}\n\n'
    buf = parseSseFrames(buf, (ev, data) => events.push({ ev, data }))

    expect(buf).toBe('')
    expect(events).toEqual([
      { ev: 'session', data: '{"session_id":"diag_123"}' },
      { ev: 'text_delta', data: '{"content":"诊断完成"}' }
    ])
  })

  test('renders Markdown headings, tables, and code blocks cleanly', () => {
    const md = [
      '## ① 定性与证据锚点',
      '命中 `[Chunk #1]` 存在噪声：',
      '',
      '| 指标 | 得分 | 状态 |',
      '|---|---|---|',
      '| precision | 0.387 | FAIL |',
      '',
      '```json',
      '{"enable_rerank": true}',
      '```'
    ].join('\n')

    const { container, getByTestId } = render(<DiagnosisMarkdownContent content={md} />)
    const body = getByTestId('diagnosis-markdown-body')
    expect(body.querySelector('h2')?.textContent).toContain('① 定性与证据锚点')
    expect(body.querySelector('table')).toBeTruthy()
    expect(body.querySelectorAll('td').length).toBe(3)
    expect(container.textContent).toContain('enable_rerank')
  })

  test('renders drawer history controls, context badges, and apply-params callback', () => {
    let appliedMode: string | undefined
    let appliedTopK: number | undefined

    const { getByText, getByTestId } = render(
      <EvaluationDiagnosisDrawer
        isOpen={true}
        context={{
          task_id: 'matrix_12345678',
          mode: 'mix',
          test_number: 3,
          baseline_task_id: 'matrix_00001111',
          baseline_mode: 'hybrid'
        }}
        onClose={() => {}}
      />
    )
    expect(getByTestId('eval-diagnosis-drawer')).toBeTruthy()
    expect(getByTestId('diagnosis-history-toggle')).toBeTruthy()
    expect(getByTestId('diagnosis-new-session')).toBeTruthy()
    expect(getByText(/用例 #3/)).toBeTruthy()
    expect(getByText(/对比基线 #00001111/)).toBeTruthy()

    const card = render(
      <DiagnosisOptimizationCard
        plan={normalizeOptimizationPlan({
          title: '收敛 Top-K 并开启重排',
          root_cause_layer: 'retrieval_or_generation_gap',
          summary: '精确度过低',
          recommended_params: { mode: 'hybrid', top_k: 20, enable_rerank: true },
          action_items: [{ title: '调优参数', target: 'retrieval_params', before: '40', after: '20' }]
        })}
        context={{ task_id: 'matrix_12345678', mode: 'mix', dataset_name: 'bench.json' }}
        onApplyParams={(params) => {
          appliedMode = params.mode
          appliedTopK = params.top_k
        }}
      />
    )

    fireEvent.click(card.getByText('应用参数重跑打擂'))
    expect(appliedMode).toBe('hybrid')
    expect(appliedTopK).toBe(20)
  })

  test('auto-resumes active running session via /stream when drawer re-opens', async () => {
    let streamCalled = false
    let phase: 'running' | 'completed' = 'running'

    stubFetch((async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/ops/evaluation/diagnosis/sessions?')) {
        return new Response(
          JSON.stringify({
            sessions: [
              {
                session_id: 'diag_running_1',
                task_id: 'matrix_resume_1',
                mode: 'mix',
                test_number: null,
                baseline_task_id: '',
                baseline_mode: '',
                project_id: 'p1',
                dataset_name: 'd1',
                title: '为什么 mix 分数最低',
                message_count: 2,
                last_preview: '正在执行工具: read_run_overview',
                created_at: '2026-12-02T05:00:00Z',
                updated_at: '2026-12-02T05:00:10Z',
                active_status: phase
              }
            ]
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      if (url.endsWith('/ops/evaluation/diagnosis/sessions/diag_running_1')) {
        return new Response(
          JSON.stringify({
            session_id: 'diag_running_1',
            task_id: 'matrix_resume_1',
            mode: 'mix',
            test_number: null,
            baseline_task_id: '',
            baseline_mode: '',
            project_id: 'p1',
            dataset_name: 'd1',
            title: '为什么 mix 分数最低',
            message_count: 2,
            last_preview: '正在执行工具: read_run_overview',
            created_at: '2026-12-02T05:00:00Z',
            updated_at: '2026-12-02T05:00:10Z',
            active_status: 'running',
            messages: [
              { id: 'u1', role: 'user', content: '为什么 mix 分数最低？' },
              { id: 'a1', role: 'assistant', content: '', tools: [{ name: 'read_run_overview', ok: true }] }
            ]
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      if (url.includes('/ops/evaluation/diagnosis/sessions/diag_running_1/stream')) {
        streamCalled = true
        phase = 'completed'
        const encoder = new TextEncoder()
        const body = new ReadableStream({
          start(controller) {
            controller.enqueue(encoder.encode('event: session\ndata: {"session_id":"diag_running_1"}\n\n'))
            controller.enqueue(
              encoder.encode('event: tool_call\ndata: {"name":"read_run_overview","arguments":{"task_id":"matrix_resume_1"}}\n\n')
            )
            controller.enqueue(
              encoder.encode('event: tool_result\ndata: {"name":"read_run_overview","ok":true,"preview":"ok"}\n\n')
            )
            controller.enqueue(
              encoder.encode('event: text_delta\ndata: {"content":"重连后续流输出：mix 模式因检索噪音被稀释导致扣分。"}\n\n')
            )
            controller.enqueue(encoder.encode('event: done\ndata: {"tool_calls_used":1,"budget_exhausted":false}\n\n'))
            controller.close()
          }
        })
        return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
      }
      return new Response('{}', { status: 200 })
    }) as typeof fetch)

    const { getByText } = render(
      <EvaluationDiagnosisDrawer
        isOpen={true}
        context={{ task_id: 'matrix_resume_1', mode: 'mix' }}
        onClose={() => {}}
      />
    )

    await waitFor(() => {
      expect(streamCalled).toBe(true)
      expect(getByText(/重连后续流输出：mix 模式因检索噪音被稀释导致扣分/)).toBeTruthy()
    })
  })

  test('does not spin forever on completed historical message with empty content', async () => {
    stubFetch((async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/ops/evaluation/diagnosis/sessions?')) {
        return new Response(
          JSON.stringify({
            sessions: [
              {
                session_id: 'diag_hist_empty',
                task_id: 'matrix_hist_1',
                mode: 'mix',
                test_number: null,
                baseline_task_id: '',
                baseline_mode: '',
                project_id: 'p1',
                dataset_name: 'd1',
                title: '历史未完成会话',
                message_count: 2,
                last_preview: '',
                created_at: '2026-12-02T05:00:00Z',
                updated_at: '2026-12-02T05:00:10Z',
                active_status: 'completed'
              }
            ]
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      if (url.endsWith('/ops/evaluation/diagnosis/sessions/diag_hist_empty')) {
        return new Response(
          JSON.stringify({
            session_id: 'diag_hist_empty',
            task_id: 'matrix_hist_1',
            mode: 'mix',
            test_number: null,
            baseline_task_id: '',
            baseline_mode: '',
            project_id: 'p1',
            dataset_name: 'd1',
            title: '历史未完成会话',
            message_count: 2,
            last_preview: '',
            created_at: '2026-12-02T05:00:00Z',
            updated_at: '2026-12-02T05:00:10Z',
            active_status: 'completed',
            messages: [
              { id: 'u1', role: 'user', content: '为什么？' },
              { id: 'a1', role: 'assistant', content: '', tools: [{ name: 'read_run_overview', ok: true }] }
            ]
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      return new Response('{}', { status: 200 })
    }) as typeof fetch)

    const { getByText, queryByText } = render(
      <EvaluationDiagnosisDrawer
        isOpen={true}
        context={{ task_id: 'matrix_hist_1', mode: 'mix' }}
        onClose={() => {}}
      />
    )

    const restoreBtn = await waitFor(() => getByText('恢复上次对话'))
    fireEvent.click(restoreBtn)

    await waitFor(() => {
      expect(getByText(/该轮取证已停止且未生成最终正文/)).toBeTruthy()
      expect(queryByText(/正在取证与分析链路/)).toBeNull()
    })
  })
})
