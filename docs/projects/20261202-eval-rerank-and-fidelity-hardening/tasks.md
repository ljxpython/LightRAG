# 任务列表

## 进度追踪

| Task | 状态 | 负责环境 |
|---|---|---|
| Task 1.1: 新增 `/ops/evaluation/query` 保序评测端点并改造 Runner 取数 | [x] 已完成 | sshmy2 |
| Task 1.2: 修复在线编辑题库 `PUT` 清空 `test_cases` 与丢元字段 Bug | [x] 已完成 | sshmy2 |
| Task 1.3: 修复 `compare_evaluation_runs` 与诊断工具字段及指标名错配 | [x] 已完成 | sshmy2 |
| Task 2.1: 补齐 `eval_runs` 超参持久化、历史展示与重跑闭环 | [x] 已完成 | sshmy2 |
| Task 2.2: 对齐 `EVAL_MAX_CONTEXTS` 裁判上限、默认 `top_k` 与真实 Rerank 日志 | [x] 已完成 | sshmy2 |
| Task 2.3: 扩展 `chunk_top_k` / `rerank` 矩阵维度并实现按 `task_id` 归档隔离 | [x] 已完成 | sshmy2 |
| Task 3.1: 治理 `eval_engine` 空壳与统一 MLflow Experiment ID 解析 | [x] 已完成 | sshmy2 |
| Task 3.2: 编写自动化单测并在 `sshmy2` 完成 4 级生产验收 | [x] 已完成 | sshmy2 |

## 任务详情

### Task 1.1: 新增 `/ops/evaluation/query` 保序评测端点并改造 Runner 取数
- **改动内容：**
  1. 在 `run_lightrag_webui_server.py` 的 `ops_router` 下新增 `POST /ops/evaluation/query`（零侵入 `lightrag/`），通过 `dynamic_rag_proxy.ensure_instance(tenant_id, project_id)` 获取多租户实例并调用 `await rag.aquery_llm(query, param=...)`，直接返回：
     - `response`（生成回答文本）；
     - `ordered_chunks`（`data.chunks` 原始有序切片列表，保留 `process_chunks_unified` 经过 Rerank 与阈值过滤后的真实顺序，不再经过 `references` 按文件频次重组，也不丢弃 `unknown_source` 切片）；
     - `retrieval_meta`（实际生效的 `mode`、`top_k`、`chunk_top_k`、`enable_rerank`、`rerank_configured`、`min_rerank_score`、`chunks_count`）。
  2. 更新 `evaluation/deepeval_runner.py` 与 `evaluation/runner.py` 中的 `query_lightrag()`：优先请求 `/ops/evaluation/query` 提取 `ordered_chunks` 作为评测 `contexts`（并记录真实 `rerank_configured` 状态）；若目标服务为未挂载 `/ops/evaluation` 的原生上游实例（404），则自动降级为 `/query/data` + `/query` 兜底。
- **代码位置：** `run_lightrag_webui_server.py` (`ops_router`)、`evaluation/deepeval_runner.py` → `query_lightrag()`、`evaluation/runner.py` → `query_lightrag()`
- **预期结果：** 评测获取到的 `contexts` 顺序与送入生成大模型的 Rerank 排序 100% 一致，不再因按 `file_path` 频次聚合而扭曲 `ContextualPrecision` / `ContextPrecision`，也不再丢弃无来源路径切片。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "ordered_chunks" -v`

### Task 1.2: 修复在线编辑题库 `PUT` 清空 `test_cases` 与丢元字段 Bug
- **改动内容：**
  1. 修复 `run_lightrag_webui_server.py` → `update_evaluation_dataset()`：落盘 JSON 时保留原文件顶层元数据（`dataset_name`、`project`、`engine`、`model` 等），同时写入 `"test_cases": cases` 与 `"total_cases": len(cases)`（若需兼容前端旧读取逻辑，可仅保留一份规范 `"test_cases"`，因为 `GET` 端点已兼容映射 `data["cases"] = data["test_cases"]`，避免双写膨胀或不一致）。
  2. 修复 `lightrag_webui/src/features/evaluation/EvaluationStudio.tsx` → `handleSaveDataset()`：保存时展开保留每条考题的原有字段（如 `test_id`、`challenge_type`、`assertion_rule`、`counterfactual_fake_answer`、`source_docs`、`evolution_type`、`contexts`），仅覆盖更新编辑过的 `question`、`ground_truth`、`contexts` / `context`。
- **代码位置：** `run_lightrag_webui_server.py` → `update_evaluation_dataset()`、`lightrag_webui/src/features/evaluation/EvaluationStudio.tsx` → `handleSaveDataset()`
- **预期结果：** 在 WebUI 编辑并保存任意题库（含 RGB 反事实/拒答及 MultiHop 题库）后，`deepeval_runner.py` 与 `runner.py` 可正常读取全部用例并保留专项断言元数据。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "dataset_update_preserves_test_cases" -v`

### Task 1.3: 修复 `compare_evaluation_runs` 与诊断工具字段及指标名错配
- **改动内容：**
  1. 修复 `run_lightrag_webui_server.py` → `compare_evaluation_runs()`：构建 `comp_case_map` 时使用 `(c.get("question") or c.get("query") or "").strip()`，并在缺失时支持按 `test_number` 兜底匹配；指标对比列表改为覆盖 `["faithfulness", "answer_relevancy", "contextual_recall", "contextual_precision", "refusal_assertion", "counterfactual_assertion"]`。
  2. 同步修复 `evaluation/diagnosis/tools.py` → `tool_compare_eval_runs()` 中的 `metric_keys`，将无效的 `"counterfactual"` 替换为 `"refusal_assertion"` 与 `"counterfactual_assertion"`（对不存在的指标返回 `None` 或仅在存在样本时纳入统计，避免污染普通题库对比视图）。
  3. 同步增强 `evaluation/diagnosis/tools.py` → `tool_read_run_overview()` 与 `tool_list_dataset_run_history()`，返回 `chunk_top_k`、`enable_rerank`、`user_prompt` 等参数信息，方便诊断 Agent 做归因。
- **代码位置：** `run_lightrag_webui_server.py` → `compare_evaluation_runs()`、`evaluation/diagnosis/tools.py` → `tool_compare_eval_runs()` / `tool_read_run_overview()`
- **预期结果：** 用例对撞严格按题目文本对齐，不再受数组顺序错位影响；RGB 拒答与反事实指标在对比面板和诊断 Agent 中均正常展示 Delta。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "compare_runs" -v`

### Task 2.1: 补齐 `eval_runs` 超参持久化、历史展示与重跑闭环
- **改动内容：**
  1. 修改 `catalog_manager.py`：`eval_runs` 表新增并自动 `ALTER TABLE` 迁移 `chunk_top_k INTEGER`、`enable_rerank INTEGER`（`None`/`False`/`True` 映射 `NULL`/`0`/`1`）、`user_prompt TEXT`、`max_total_tokens INTEGER`、`params_json TEXT` 列；更新 `record_eval_run()`、`list_eval_runs()`、`get_eval_run()` 读写上述字段。
  2. 修改 `run_lightrag_webui_server.py`：`run_matrix_evaluation_endpoint()` 入库完整超参；`list_evaluation_runs()` 与 `get_evaluation_run_detail()` 合并内存态和 SQLite 态返回 `chunk_top_k`、`enable_rerank`、`user_prompt`、`max_total_tokens`。
  3. 修改 `lightrag_webui/src/features/evaluation/EvaluationTaskCenter.tsx`：历史任务卡片、多维子卡片、重跑确认弹窗展示 `Chunk Top-K` 与 `Rerank` 状态徽标；`executeRerunTask()` 完整回传 `chunk_top_k`、`enable_rerank`、`user_prompt`、`max_total_tokens`。
  4. 修正 `evaluation/deepeval_runner.py` 与 `evaluation/runner.py` 的启动日志：明确输出 `显式开启 / 显式关闭 / 跟随服务端默认` 及真实 `rerank_configured` 状态，不再错误打印“启用重排: 是”。
- **代码位置：** `catalog_manager.py`、`run_lightrag_webui_server.py`、`lightrag_webui/src/features/evaluation/EvaluationTaskCenter.tsx`、`evaluation/deepeval_runner.py`、`evaluation/runner.py`
- **预期结果：** 任意历史打擂实验均可追溯完整超参并一键原样重跑复现。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "eval_run_params_persistence" -v`

### Task 2.2: 对齐 `EVAL_MAX_CONTEXTS` 裁判上限、默认 `top_k` 与真实 Rerank 日志
- **改动内容：**
  1. 修改 `evaluation/deepeval_runner.py` → `evaluate_single_case_deepeval()` 与 `run_deepeval_suite()`：将实际生效的 `effective_chunk_top_k`（默认 `20` 或用户传入值）传入单题评测函数，裁判截断上限取 `max(int(os.getenv("EVAL_MAX_CONTEXTS", "20")), effective_chunk_top_k)`（并设硬安全上限如 `50` 防撑爆），消除生成模型看了 20 条而裁判只看 15 条的视野剪刀差。
  2. 修改 `lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`：将前端初始 `topK` 默认值从 `60` 统一对齐后端 `40`，并在 UI 文案中明确区分「KG 召回限制 (`top_k`)」与「切片与 Rerank 上限 (`chunk_top_k`)」的作用范围。
- **代码位置：** `evaluation/deepeval_runner.py` → `evaluate_single_case_deepeval()` / `run_deepeval_suite()`、`lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`
- **预期结果：** 只要在合理范围内调大 `chunk_top_k`，裁判大模型都能看到与生成模型完全一致的切片集合。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "judge_context_limit" -v`

### Task 2.3: 扩展 `chunk_top_k` / `rerank` 矩阵维度并实现按 `task_id` 归档隔离
- **改动内容：**
  1. 扩展 `evaluation/deepeval_runner.py` CLI 参数：新增 `--matrix-chunk-top-k`（逗号分隔）、`--matrix-rerank`（逗号分隔 `true,false`）与 `--task-id`（可选）；每轮矩阵子任务产出绑定唯一的 `variant_key`（如 `${mode}_topk${top_k}_ctk${chunk_top_k}_rerank${rerank}`），并保存到 `evaluation/results/{task_id}/`（未传 `task_id` 时兼容原目录），同时将完整的 `run_name` 与 `rerank_effective` 写入 MLflow。
  2. 修改 `run_lightrag_webui_server.py`：`MatrixRunRequest` 支持可选 `matrix_chunk_top_k: Optional[List[int]]` 与 `matrix_rerank: Optional[List[bool]]`；`_run_matrix_evaluation_bg` 传入 `--task-id tid` 并精确收集所有子轮次 `[MATRIX_SUMMARY]` 与报告文件路径，废除 `_ensure_eval_mode_breakdown` 中依赖 `all_reports[-len(modes):]` 盲猜文件的危险逻辑；`get_evaluation_run_detail` 支持按 `variant_key` 或 `mode` 精确检索子结果。
  3. 更新 `lightrag_webui/src/features/evaluation/EvaluationStudio.tsx` 与 `EvaluationTaskCenter.tsx`：支持在矩阵弹窗快速勾选「Rerank 对照实验（开启 vs 关闭）」或输入多组 `Chunk Top-K`，并在任务中心以 `variant_key || mode` 唯一标识展示对比子卡片。
- **代码位置：** `evaluation/deepeval_runner.py`、`run_lightrag_webui_server.py`、`lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`、`lightrag_webui/src/features/evaluation/EvaluationTaskCenter.tsx`
- **预期结果：** 支持并发运行多个矩阵任务而绝不串台；用户可一键发起 `enable_rerank=true` vs `false` 以及不同 `chunk_top_k` 的横向科学对照。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "matrix_isolation" -v`

### Task 3.1: 治理 `eval_engine` 空壳与统一 MLflow Experiment ID 解析
- **改动内容：**
  1. 清理 `eval_engine` 空壳传参：在 `run_lightrag_webui_server.py` 中明确校验 `eval_engine`（若当前 WebUI 矩阵仅支持 `deepeval`，则显式报错拒绝未知引擎或在前端移除误导性状态字段；若保留 `ragas` 选项则接通 `evaluation/runner.py` 并对齐输出契约，优先遵循 KISS 原则统一主链路并在 UI 明确标明引擎）。
  2. 消除 `run_lightrag_webui_server.py` 中硬编码的 MLflow Experiment ID（当前同时存在 `"9"` 与 `"11"` 冲突），统一从 `MLflowEvaluationTracker` / `MLFLOW_EXPERIMENT_ID` 环境变量解析真实实验 ID 并持久化至 `eval_runs` 或 `result_url` / `traces_url`。
- **代码位置：** `run_lightrag_webui_server.py`、`lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`
- **预期结果：** 消除无效空壳参数与错误的 MLflow 跳转链接。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_eval_rerank_and_fidelity.py -k "mlflow_url_and_engine" -v`

### Task 3.2: 编写自动化单测并在 `sshmy2` 完成 4 级生产验收
- **改动内容：**
  1. 在 `tests/test_eval_rerank_and_fidelity.py` 补充上述全部场景的单元测试与集成测试。
  2. 在 `sshmy2` 宿主机执行前端构建（`npm run build` 更新 `lightrag/api/webui` 产物，注意确认构建产物路径规范，不改动 `lightrag/` 源码逻辑）、重启服务并运行真实对照实验（同一题库 `enable_rerank=true` vs `enable_rerank=false`），验证 `ordered_chunks`、`ContextualPrecision`、历史展示、重跑与对比全链路闭环。
- **代码位置：** `tests/test_eval_rerank_and_fidelity.py`
- **预期结果：** 全量单测与 4 级生产流水线验证通过。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/ -v`
