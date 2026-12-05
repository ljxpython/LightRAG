# 检索模式、Rerank 与分块路由对照实验及超参推荐

- **时间：** 2026-12-05
- **目标：** 基于 `POST /ops/evaluation/query`（保序 `ordered_chunks`）新评测链路，选取有代表性的小规模基准子集跑通 `naive` / `mix` / `mix + rerank` 三组对照基线，系统定位排序失真与延迟瓶颈，迭代调优并输出可复现的生产推荐超参。
- **影响模块：** `evaluation/deepeval_runner.py`, `evaluation/datasets/`, `docs/projects/20261205-retrieval-rerank-ablation/`, `sandbox_storage/__default/eval_rgb_zh`, `sandbox_storage/__default/eval_multihop`
- **状态：** 规划中

## 核心承诺
- **平台端改动：** 0 行代码修改（完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 保持官方纯净，可随时升级）
- **数据真实性：** 废除 `2026-11-12`（`deepeval_report_20261112_183739.json`）旧链路占位数据，所有对照矩阵必须在 `sshmy2` 上通过 `/ops/evaluation/query` 重新实测产出。

## 方案概述

1. **代表性基准子集选型（控制成本与覆盖度）**
   - **第一梯队（立即可跑，`eval_rgb_zh` 90/90 文档已 `processed`）：**
     - `rgb_zh_noise.json`（30 题，`noise_robustness`）：专门检验高噪语料下的排序抗噪能力，直击 Contextual Precision 痛点。
     - `rgb_zh_integration.json`（30 题，`information_integration`）：检验多片段信息整合召回与前排聚集能力。
   - **第二梯队（需先修复入库，`eval_multihop` 当前仅 36/129 `processed`）：**
     - `multihop_benchmark.json`（40 题：`inference` / `comparison` / `temporal` / `null_query` 各 10 题）：题型最均衡，但须先清理/重跑卡在 `parsing(81)/analyzing(9)/processing(3)` 的 93 篇文档后再开跑。
2. **三组对照实验矩阵（控制变量：`top_k=40`, `chunk_top_k=20`）**
   - Group A：基线组（`--mode naive`，`--no-rerank`）
   - Group B：混检组（`--mode mix`，`--no-rerank`）
   - Group C：混检 + 重排组（`--mode mix`，`--enable-rerank`）
3. **归因诊断与定向调优**
   - 对比 `Contextual Recall` / `Contextual Precision` / `Faithfulness` / `Answer Relevancy` 及分段延迟（检索 + 重排）。
   - 针对低 Precision 用例抽查 `ordered_chunks` 与 DeepEval 扣分 `reasons`，视瓶颈开展 `chunk_top_k` 消融（10/15/20）与 F/R/P/V 分块路由对比，最终沉淀默认推荐参数。
