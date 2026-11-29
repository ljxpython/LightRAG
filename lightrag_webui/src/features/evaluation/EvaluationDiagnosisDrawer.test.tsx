/// <reference types="bun" />
import { afterEach, describe, expect, test } from 'bun:test'
import { cleanup, fireEvent, render } from '@testing-library/react'

import {
  formatOptimizationPlanMarkdown,
  normalizeOptimizationPlan,
  parseSseFrames
} from '@/api/diagnosis'
import EvaluationDiagnosisDrawer, {
  DiagnosisMarkdownContent,
  DiagnosisOptimizationCard
} from './EvaluationDiagnosisDrawer'

afterEach(() => {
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
})
