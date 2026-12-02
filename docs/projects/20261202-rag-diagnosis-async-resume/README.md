# RAG 评测诊断专家后台异步化与断线重连 (Async Resume)

- **时间：** 2026-12-02
- **目标：** 解决 `EvaluationDiagnosisDrawer` 退出后再次进入导致对话中止且无限转圈的问题，实现诊断推理后台异步执行、退出不中断、重进自动续流与完整持久化。
- **影响模块：** `evaluation/diagnosis/`、`catalog_manager.py`、`run_lightrag_webui_server.py`、`lightrag_webui/src/api/diagnosis.ts`、`lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.tsx`、`tests/test_eval_diagnosis.py`、`lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.test.tsx`
- **状态：** 已完成

## 核心承诺
- **平台端改动：** 0 行代码修改（完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 保持官方纯净，可随时升级）

## 方案概述

### 1. 根因总结
1. 前端 `EvaluationDiagnosisDrawer` 在 `!isOpen` 时触发 `abortRef.current?.abort()` 切断 SSE 连接，并清空内存状态。
2. 后端 `POST /ops/evaluation/diagnosis/chat` 将 `stream_diagnosis_chat` 绑死在 `StreamingResponse` 生成器生命周期内，前端断连即中止推理，且在 `finally` 块中将 `assistant_text=""`、`error=None` 的半截工具调用记录写入 SQLite。
3. 再次进入恢复历史时，前端仅凭 `!msg.content && !msg.error` 渲染 `正在取证与分析链路...`，导致在无后台任务运行时无限假转圈。

### 2. 方案设计（后端独立任务 + 事件缓冲订阅 + 前端无感续接）
- **后端任务管理器 (`evaluation/diagnosis/runner.py`)**：
  - 按 `session_id` 维护内存运行态 `DiagnosisRunState`，使用独立 `asyncio.Task` 驱动 `stream_diagnosis_chat`，彻底解耦 HTTP SSE 连接生命周期。
  - 缓存本轮事件序列 `events` 并通过 `asyncio.Condition` 通知订阅者；仅在后台任务真正结束（完成或异常）后，由后台任务自身将完整轮次写入 `catalog_manager`。
  - 新增 `GET /ops/evaluation/diagnosis/sessions/{session_id}/stream` 接口支持断线重连续流；`POST /ops/evaluation/diagnosis/chat` 保持原有 SSE 契约完全向后兼容。
  - `GET /ops/evaluation/diagnosis/sessions` 与 `GET /ops/evaluation/diagnosis/sessions/{session_id}` 合并返回当前内存中 `running` 态会话的实时快照与 `active_status` 标识。
- **前端无感续接 (`diagnosis.ts` + `EvaluationDiagnosisDrawer.tsx`)**：
  - 抽屉关闭仅断开观察型 SSE 连接，不中止后端任务。
  - 重新打开抽屉或加载历史会话时，若发现该 Run 存在 `active_status === 'running'` 的会话（或自动恢复当前 Run 最新活跃会话），自动连接 `/stream` 续接未完成的实时输出；若后台已跑完，则直接展示完整诊断报告。
  - 渲染层增加状态兜底：仅当 `streaming` 为真且为最后一条消息时才展示“正在取证与分析链路...”加载动画，杜绝历史残缺记录无限假转圈。
