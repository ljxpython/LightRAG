# 评测链路 Rerank 保序、参数闭环与真值对齐加固

- **时间：** 2026-12-02
- **目标：** 修复评测模块在 Rerank 排序失真、题库编辑契约断裂、历史对比错配与超参无法复现等方面的 P0/P1 级架构缺陷，构建可信、可复现、支持 Rerank 与 Top-K 多维对照的工业级评测闭环。
- **影响模块：** `run_lightrag_webui_server.py`, `catalog_manager.py`, `evaluation/deepeval_runner.py`, `evaluation/runner.py`, `evaluation/diagnosis/tools.py`, `lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`, `lightrag_webui/src/features/evaluation/EvaluationTaskCenter.tsx`, `tests/test_eval_rerank_and_fidelity.py`
- **状态：** 已完成（已于 `sshmy2` 实测验收通过，待用户确认提交）

## 核心承诺
- **平台端改动：** 0 行代码修改（完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 保持官方纯净，0 行修改，可随时升级）

## 方案概述

本次改造围绕评测系统的“**真值可信度**”与“**实验可复现性**”两条主线展开，所有增强均收敛在外挂网关、评测 Runner 与 WebUI 前端，绝不修改 `lightrag/` 上游核心源码：

1. **P0 真值链路与数据契约止血（保证测得准、不丢题）**
   - **保序切片取数**：针对 `/query` 返回的 `references` 按文件频次聚合会打乱 Rerank 切片排序、并丢弃无 `file_path` 切片的问题，在外挂服务端 `run_lightrag_webui_server.py` 的 `ops_router` 新增 `POST /ops/evaluation/query` 专用评测端点（内部直接调用 `rag.aquery_llm()`），单次请求同时返回生成回答 `answer` 与 `process_chunks_unified` 处理后的原始有序切片 `ordered_chunks`（保留 `rerank_score` 排序与完整切片），`deepeval_runner.py` 与 `runner.py` 优先走该端点（兼容降级 `/query/data` + `/query`），彻底还原 `ContextualPrecision` 的位置敏感评分。
   - **题库保存契约修复**：修复 `PUT /ops/evaluation/datasets/{dataset_name}` 落盘只写 `"cases"` 而抹除 `"test_cases"` 的 Bug，并修复前端 `EvaluationStudio.tsx` 保存时丢失 `challenge_type`、`assertion_rule`、`counterfactual_fake_answer`、`source_docs` 等元字段的问题。
   - **对撞对比字段对齐**：修复 `compare_evaluation_runs` 按 `"query"` 建索引导致命中失败的 Bug（兼容 `"question"`），并将对比指标与诊断工具 `tool_compare_eval_runs` 对齐至 `refusal_assertion` / `counterfactual_assertion`。

2. **P1 Rerank & Top-K 参数闭环与多维矩阵打擂（保证可对照、可复现）**
   - **超参持久化与一键重跑闭环**：扩展 SQLite `eval_runs` 表结构（新增 `chunk_top_k`、`enable_rerank`、`user_prompt`、`max_total_tokens`、`params_json`），在任务大厅展示完整检索超参，并在点击「重跑打擂」时 100% 还原所有参数。
   - **裁判视野与默认参数对齐**：消除 `EVAL_MAX_CONTEXTS=15` 与服务端默认 `CHUNK_TOP_K=20` 之间的剪刀差（裁判切片上限动态对齐 `max(EVAL_MAX_CONTEXTS, effective_chunk_top_k)`），统一前后端默认 `top_k=40`，并在日志中如实输出服务端是否真实挂载 `rerank_model_func`。
   - **真实多维矩阵与任务隔离归档**：为 `deepeval_runner.py` 扩展 `--matrix-chunk-top-k`、`--matrix-rerank` 及 `--task-id`（按任务隔离输出或精确文件清单绑定），废除按文件修改时间倒数切片猜测 `mode_breakdown` 的脆弱兜底逻辑，让前端支持同一检索模式下的 `rerank=true/false` 与不同 `chunk_top_k` 横向对照。

3. **P2 工程清理与一致性收尾**
   - 治理 `eval_engine` 空壳传参（明确接通或禁用无效选项）与 `run_lightrag_webui_server.py` 中硬编码 `"9"` / `"11"` MLflow Experiment ID 的冲突，统一通过 `MLflowEvaluationTracker` 动态解析。
