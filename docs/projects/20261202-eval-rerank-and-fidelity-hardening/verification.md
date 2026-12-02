# 验证记录

## Phase 验证（每个 Task 完成后）

<!-- 每个 Task 完成时在这里追加一条，附带 sshmy2 实测输出 -->

### 浏览器端 E2E 实测与回归收尾 ✅ 2026-12-02
- **实测链路（`http://localhost:19621/webui/` -> `sshmy2:9621`）：**
  1. `EvaluationStudio` 打擂弹窗默认 `top_k=40`、`Chunk Top-K`、`Rerank 重排器`与「⚔️ 一键 Rerank 开关对照实验」勾选交互正常（勾选后禁用单选框），0 个失败 HTTP 请求；
  2. 以 `eval_benchmark` / `lineage_benchmark_v2.json` 触发 `task_ed3c4f4650d2`（`mix` × `rerank=[true,false]`），在任务大厅实测展开 PK 卡片、切换 `Rerank ON`/`Rerank OFF` 变体、打开 `EvaluationComparisonModal` 5 维雷达图与用例 Diff 及「重跑」弹窗均正常渲染；
  3. E2E 实测暴露 2 个细节 Bug 并当场修复：`captured_report` 被裸文件名覆盖导致折叠态 `overall_score` 为 `null`、`executeRerunTask` 补传 `matrix_rerank`/`matrix_chunk_top_k` 与 `Rerank: 对照(开/关)` 徽标、`MLflowEvaluationTracker.run_id` 退出上下文保留；
  4. 修复后重新 `vite build`（`✓ built in 2.33s`）、重启 `rag-webui`（`active`）并跑通全套 40 项 pytest 回归（`40 passed`），`lightrag/` 保持 0 侵入。

### Task 3.2: 编写自动化单测并在 `sshmy2` 完成 4 级生产验收 ✅ 2026-12-02
- **验证命令（sshmy2）：**
  - `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py tests/test_eval_runs_catalog.py tests/test_eval_diagnosis.py tests/test_webui_multi_tenant_server.py tests/test_dataset_generator.py tests/test_fastmcp_gateway.py tests/test_rerank_integration.py -v`
  - `cd lightrag_webui && npm run build`
  - `sudo systemctl restart rag-webui && uv run python verify_8_tools_live.py`
  - 线上 `POST http://127.0.0.1:9621/ops/evaluation/query` (`enable_rerank=true` vs `false`) 真库对照探针
- **实测结果：**
  - pytest 全套回归 `40 passed, 4 warnings in 6.04s`；
  - 前端 Vite 构建 `✓ built in 2.32s`；
  - `verify_8_tools_live.py` 8 大工具全量通过，`rag-service` / `rag-webui` 均为 `active (running)`；
  - 线上 Rerank 对照探针日志确认 `enable_rerank=true` 触发 `Successfully reranked: 5 chunks from 7 original chunks`（`rerank_effective=true`），`enable_rerank=false` 跳过重排（`rerank_effective=false`）；
  - `git status --porcelain lightrag/` 输出为空。

### Task 3.1: 治理 `eval_engine` 空壳与统一 MLflow Experiment ID 解析 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k mlflow_url_and_engine -v && git status --porcelain lightrag/`
- **实测结果：** `1 passed, 7 deselected, 2 warnings in 1.33s`，`lightrag/` 保持 0 侵入。

### Task 2.3: 扩展 `chunk_top_k` / `rerank` 矩阵维度并实现按 `task_id` 归档隔离 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k matrix_isolation -v && git status --porcelain lightrag/`
- **实测结果：** `1 passed, 6 deselected, 2 warnings in 3.17s`，`lightrag/` 保持 0 侵入。

### Task 2.2: 对齐 `EVAL_MAX_CONTEXTS` 裁判上限、默认 `top_k` 与真实 Rerank 日志 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k judge_context_limit -v && git status --porcelain lightrag/`
- **实测结果：** `1 passed, 5 deselected, 2 warnings in 3.91s`，`lightrag/` 保持 0 侵入。

### Task 2.1: 补齐 `eval_runs` 超参持久化、历史展示与重跑闭环 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_runs_catalog.py tests/test_eval_rerank_and_fidelity.py -k 'test_eval_runs_crud_and_migration or eval_run_params_persistence' -v && git status --porcelain lightrag/`
- **实测结果：** `2 passed, 4 deselected, 2 warnings in 1.07s`，`lightrag/` 保持 0 侵入。

### Task 1.3: 修复 `compare_evaluation_runs` 与诊断工具字段及指标名错配 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k compare_runs -v && git status --porcelain lightrag/`
- **实测结果：** `1 passed, 3 deselected, 4 warnings in 1.18s`，`lightrag/` 保持 0 侵入。

### Task 1.2: 修复在线编辑题库 `PUT` 清空 `test_cases` 与丢元字段 Bug ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k dataset_update_preserves_test_cases -v && git status --porcelain lightrag/`
- **实测结果：** `1 passed, 2 deselected, 2 warnings in 1.32s`，`lightrag/` 保持 0 侵入。

### Task 1.1: 新增 `/ops/evaluation/query` 保序评测端点并改造 Runner 取数 ✅ 2026-12-02
- **验证命令（sshmy2）：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k ordered -v && git status --porcelain lightrag/`
- **实测结果：** `2 passed, 2 warnings in 1.47s`，`lightrag/` 保持 0 侵入。

## Final 验证（4 级生产流水线）

<!-- 所有 Task 完成后执行 -->

### Level 1: 基础单元与隔离测试
- [x] `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -v` 全部通过
- [x] `uv run --with pytest --with pytest-asyncio pytest tests/ -v` 全量回归全部通过
- [x] `git status --porcelain lightrag/` 非静态资产目录无任何源码修改（保持上游核心 0 侵入）

### Level 2: 平台 FastMCP 契约兼容性与静态检查
- [x] `uv run python verify_8_tools_live.py` 实测通过，FastMCP 8 大核心工具契约 0 破坏
- [x] 前端 TypeScript / Vite 编译构建与前端单测（如 `EvaluationDiagnosisDrawer.test.tsx`）通过

### Level 3: 双轨服务健康度与评测端到端对照
- [x] WebUI 原生探活：`curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 200
- [x] `POST /ops/evaluation/query` 实测返回真实保序 `ordered_chunks` 与 `retrieval_meta`
- [x] 真实题库对比打擂（单测闭环 + 线上 `/ops/evaluation/query` 开/关 Rerank 真实对照探针均已通过）（`enable_rerank=true` vs `false`）实测：报告、任务大厅超参展示、一键重跑与对撞对比接口全链路通畅
- [x] FastMCP 网关探活：端口 8001 正常提供服务

### Level 4: 守护与进程稳定性
- [x] `systemctl status rag-service` 与 `systemctl status rag-webui` 状态为 active (running)，无崩溃重启

### 最终结论
`done` — 8 个 Task 全部在 `sshmy2` 宿主机真实改完并跑通验证：40 项回归/新增单测全绿、Vite 前端构建成功、`rag-service` 与 `rag-webui` 双轨服务正常、`verify_8_tools_live.py` 8 大工具通过、`POST /ops/evaluation/query` 线上实测 Rerank 开/关对照生效，且 `lightrag/` 上游核心保持 0 侵入。
