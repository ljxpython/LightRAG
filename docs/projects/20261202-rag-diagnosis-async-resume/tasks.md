# 任务列表

## 进度追踪

| Task | 状态 | 负责环境 |
|---|---|---|
| Task 1.1: 实现后端诊断异步任务管理器 `evaluation/diagnosis/runner.py` | [x] 已完成 | sshmy2 |
| Task 1.2: 改造 `run_lightrag_webui_server.py` 诊断路由支持异步托管与断线续流 | [x] 已完成 | sshmy2 |
| Task 1.3: 升级前端 `diagnosis.ts` 与 `EvaluationDiagnosisDrawer.tsx` 支持重进自动续流与防假转圈 | [x] 已完成 | sshmy2 |
| Task 1.4: 补充前后端单测与真机 SSE 断连重连验证 | [x] 已完成 | sshmy2 |

## 任务详情

### Task 1.1: 实现后端诊断异步任务管理器
- **改动内容：** 新增 `DiagnosisRunState` 与 `DiagnosisRunManager`，支持按 `session_id` 启动独立 `asyncio.Task`、缓冲 SSE 事件流、基于 `asyncio.Condition` 广播增量事件、任务结束后统一持久化到 `catalog_mgr`，并提供实时快照查询与清理机制。
- **代码位置：** `evaluation/diagnosis/runner.py`
- **预期结果：** 即使客户端随时断开 SSE 连接，后台诊断推理仍能完整跑完并安全落库，且支持后续订阅者从任意事件偏移量续流。
- **验证项：** `uv run --with pytest --with pytest-asyncio --with httpx pytest tests/test_eval_diagnosis.py -v`
- **状态：** `[x]` 已完成

### Task 1.2: 改造 WebUI Server 诊断路由支持异步托管与断线续流
- **改动内容：**
  1. 改造 `POST /ops/evaluation/diagnosis/chat` 委托给 `DiagnosisRunManager` 启动后台任务并订阅事件流，移除断连即持久化半截空消息的 `finally` 逻辑；
  2. 新增 `GET /ops/evaluation/diagnosis/sessions/{session_id}/stream` 供前端重连续流；
  3. 更新 `GET /ops/evaluation/diagnosis/sessions` 与 `GET /ops/evaluation/diagnosis/sessions/{session_id}`，合并内存中 `running` 态会话的实时消息快照与 `active_status` 字段；`DELETE` 时若存在运行中任务则同步取消并清理。
- **代码位置：** `run_lightrag_webui_server.py` → `evaluation_diagnosis_chat_stream`、`list_eval_diagnosis_sessions`、`get_eval_diagnosis_session`、`delete_eval_diagnosis_session`
- **预期结果：** 既有 `/ops/evaluation/diagnosis/*` 契约 100% 兼容，新增断线重连与运行态查询能力。
- **验证项：** `uv run --with pytest --with pytest-asyncio --with httpx pytest tests/test_eval_diagnosis.py -v`
- **状态：** `[x]` 已完成

### Task 1.3: 升级前端 `diagnosis.ts` 与 `EvaluationDiagnosisDrawer.tsx`
- **改动内容：**
  1. `diagnosis.ts` 增加 `active_status?: 'running' | 'completed' | 'error'` 类型定义与 `streamDiagnosisSession(sessionId, handlers, signal)` 方法（连接 `/stream`）；
  2. `EvaluationDiagnosisDrawer.tsx` 打开抽屉刷新会话列表时，若当前 Run 存在 `active_status === 'running'` 的会话（或用户从历史点击加载运行中的会话），自动恢复该会话消息快照并接上 `streamDiagnosisSession` 续流；
  3. 仅在 `streaming` 为 true 时渲染末尾转圈动画，防止历史异常空消息永久假转圈。
- **代码位置：** `lightrag_webui/src/api/diagnosis.ts`、`lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.tsx`
- **预期结果：** 退出抽屉后再打开，若后台仍在取证则无缝继续输出；若已跑完则直接显示完整报告。
- **验证项：** `bun test src/features/evaluation/EvaluationDiagnosisDrawer.test.tsx` 与 `bun run build`
- **状态：** `[x]` 已完成

### Task 1.4: 补充前后端单测与真机 SSE 断连重连验证
- **改动内容：** 在 `tests/test_eval_diagnosis.py` 补充“客户端中途断开 `/chat` SSE 后后台继续完成并可从 `/stream` 续接完整事件且落库完整”的测试；在 `EvaluationDiagnosisDrawer.test.tsx` 补充加载 `active_status === 'running'` 会话自动续流的测试，并在 `sshmy2` 重启 `rag-webui.service` 完成端到端验证。
- **代码位置：** `tests/test_eval_diagnosis.py`、`lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.test.tsx`
- **预期结果：** 所有单测、构建与真机端到端验证全部通过。
- **验证项：** `uv run pytest tests/test_eval_diagnosis.py -v` + `bun test` + `bun run build` + `rag-webui.service` 探活
- **状态：** `[x]` 已完成
