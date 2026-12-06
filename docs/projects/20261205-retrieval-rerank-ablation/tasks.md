# 任务列表

## 进度追踪

| Task | 状态 | 负责环境 |
|---|---|---|
| Task 1.1: 冻结实验口径与基准子集健康检查 | [x] 已完成 | sshmy2 |
| Task 1.2: 跑通第一版三组对照实验（`eval_rgb_zh`） | [x] 已完成 | sshmy2 |
| Task 1.3: 修复 `eval_multihop` 卡死文档并补跑多跳对照（可选扩跑） | [x] 已完成 | sshmy2 |
| Task 2.1: 坏例归因分析与 `chunk_top_k` / F-R-P-V 调优消融 | [x] 已完成 | sshmy2 |
| Task 2.2: 沉淀生产推荐配置与完整实验报告 | [x] 已完成 | sshmy2 |

## 任务详情

### Task 1.1: 冻结实验口径与基准子集健康检查
- **改动内容：** 在 `sshmy2` 确认 `rag-webui`（9621）与 `rag-service`（8001）健康状态，核验 `gte-rerank-v2` 挂载有效（`rerank_effective=true`），确认 `eval_rgb_zh` 全量 90 篇文档 `processed` 状态及 `POST /ops/evaluation/query` 探针正常。
- **代码位置：** `run_lightrag_webui_server.py` → `ops_evaluation_query` / `evaluation/deepeval_runner.py`
- **预期结果：** 确认第一版基准数据集（`rgb_zh_noise.json` 30 题）与控制变量（`top_k=40`, `chunk_top_k=20`）。
- **验证项：** `curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 与 `POST /ops/evaluation/query` 单题探针。
- **状态：** `[ ]` 待开始

### Task 1.2: 跑通第一版三组对照实验（`eval_rgb_zh`）
- **改动内容：** 在 `sshmy2` 上使用 `evaluation/deepeval_runner.py` 对 `eval_rgb_zh` + `rgb_zh_noise.json`（30 题）执行三组对照实验（`naive` 无 Rerank、`mix` 无 Rerank、`mix` 开 Rerank），隔离归档至独立 `task_id` 目录。
- **代码位置：** `evaluation/deepeval_runner.py`
- **预期结果：** 产出三组完整指标（Context Recall / Contextual Precision / Faithfulness / Answer Relevancy）及分段延迟（检索 + 重排），填实对比矩阵。
- **验证项：** 检查 `evaluation/results/<task_id>/` 下生成的报告 JSON/CSV 与 `catalog.sqlite` 记录完整无报错。
- **状态：** `[ ]` 待开始

### Task 1.3: 修复 `eval_multihop` 卡死文档并补跑多跳对照（可选扩跑）
- **改动内容：** 排查 `sandbox_storage/__default/eval_multihop/active/kv_store_doc_status.json` 中卡在 `parsing(81)/analyzing(9)/processing(3)` 的 93 篇文档，清理或重新触发入库至 129/129 `processed`，再跑 `multihop_benchmark.json`（40 题）三组对照。
- **代码位置：** `sandbox_storage/__default/eval_multihop`
- **预期结果：** 多跳推理/对比/时间/拒答 4 类均衡基准就绪并产出对照数据。
- **验证项：** `kv_store_doc_status.json` 统计 `processed == 129` 且三组评测报告完整。
- **状态：** `[ ]` 待开始

### Task 2.1: 坏例归因分析与 `chunk_top_k` / F-R-P-V 调优消融
- **改动内容：** 抽取第一版中 `Contextual Precision < 0.5` 或 `Answer Relevancy` 偏低的典型用例，结合 `ordered_chunks` 排序与 DeepEval `reasons` 定位原因，针对性开展 `chunk_top_k`（10 / 15 / 20）或文档级 F/R/P/V 分块路由消融实验。
- **代码位置：** `evaluation/results/` / `chunking_routing.py`
- **预期结果：** 量化不同参数组合在精度与延迟之间的权衡曲线。
- **验证项：** 对比消融前后均值指标与 P50/P95 延迟。
- **状态：** `[ ]` 待开始

### Task 2.2: 沉淀生产推荐配置与完整实验报告
- **改动内容：** 汇总所有实测数据至 `verification.md`，给出面向不同场景（低延迟事实检索 vs 多跳复杂推理）的推荐配置（检索模式、`top_k`、`chunk_top_k`、`enable_rerank`、分块策略）。
- **代码位置：** `docs/projects/20261205-retrieval-rerank-ablation/verification.md`
- **预期结果：** 形成可复现、有真实数据支撑的生产调优推荐值。
- **验证项：** 复核文档数据与 `sshmy2` 报告文件一一对应，且 `git status --porcelain lightrag/` 为空。
- **状态：** `[ ]` 待开始
