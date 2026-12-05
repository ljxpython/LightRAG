# 验证记录

## 历史基线勘误说明
- `evaluation/results/deepeval_report_20261112_183739.json`（`eval_benchmark` / `sample_lightrag.json` 6 题）曾出现 `Faithfulness=1.0`、`Contextual Recall=1.0`、`Contextual Precision=0.1429~0.4444`（均值 `0.2794`）。
- 该数据产生于 Rerank 接入（`2026-11-19`）与 `/ops/evaluation/query` 保序改造（`2026-12-02`）之前，不可直接作为新链路基线，本专项全部重新实测。

## 实验对照矩阵（待实测填充）

### 基准 1：`eval_rgb_zh` / `rgb_zh_noise.json`（30 题，90 篇文档全部 `processed`）

#### 第一阶段：检索模式 × Rerank 基线矩阵（`Top-K=40, Chunk=20`，清洗前）

| 实验组配置 | Context Recall | Contextual Precision | Faithfulness | Answer Relevancy | 通过率 / 综合分 | 均单题 RAG 耗时 | Task ID |
|---|---|---|---|---|---|---|---|
| `naive --no-rerank` | `0.9667` | `0.8374` | `0.9903` | `0.7060` | `40.0%` / `0.8751` | `0.19s` *(缓存)* | `task_c6a082912678` |
| `naive --enable-rerank` | `1.0000` | `0.8416` | `0.9813` | `0.7770` | `53.33%` / `0.9000` | `8.11s` | `task_c6a082912678` |
| `mix --no-rerank` | `0.9667` | `0.7925` | `0.9770` | `0.6592` | `40.0%` / `0.8488` | `10.79s` | `task_c6a082912678` |
| `mix --enable-rerank` | `1.0000` | `0.8758` | `0.9512` | `0.6762` | `33.33%` / `0.8758` | `15.90s` | `task_c6a082912678` |

#### 第二阶段：`Top-K` × `Chunk Top-K` × `user_prompt` 消融矩阵（Rerank ON + 剥离 `### References` 误伤后）

| 实验组配置 | Context Recall | Contextual Precision | Faithfulness | Answer Relevancy | 通过率 / 综合分 | 均单题 RAG 耗时 | Task ID |
|---|---|---|---|---|---|---|---|
| **`mix` (`Top-K=40, Chunk=8`)** 🏆 | **`1.0000`** | **`0.8496`** | **`0.9889`** | **`0.9700`** | **`76.67%` / `0.9521`** | `8.73s` | `task_87dea286a260` |
| `mix` (`Top-K=40, Chunk=5`) | `1.0000` | `0.8246` | `0.9685` | `0.8504` | `56.67%` / `0.9109` | `7.45s` | `task_3f8439e9f2fc` |
| `mix` (`Top-K=20, Chunk=8`) | `0.9333` | `0.8470` | `0.9667` | `0.8339` | `53.33%` / `0.8952` | `9.66s` | `task_574733a6e8a9` |
| `naive` (`Top-K=40, Chunk=8`) | `0.9667` | `0.8392` | `0.8944` | `0.9044` | `56.67%` / `0.9012` | `6.75s` | `task_87dea286a260` |
| `naive` (`Top-K=40, Chunk=5`) | `1.0000` | `0.8477` | `1.0000` | `0.8650` | `56.67%` / `0.9282` | `5.74s` | `task_3f8439e9f2fc` |
| `naive` (`Top-K=20, Chunk=8`) | `0.9667` | `0.8471` | `0.9722` | `0.9361` | `63.33%` / `0.9305` | `6.69s` | `task_574733a6e8a9` |

## 生产推荐配置（基于上述实测定稿）

1. **默认高精度生产推荐（综合质量最优）：`mix` + `Rerank ON` + `Top-K=40` + `Chunk Top-K=8` + 简洁 `user_prompt`**
   - 实测表现：`Context Recall=1.0000`、`Contextual Precision=0.8496`、`Faithfulness=0.9889`、`Answer Relevancy=0.9700`、综合分 `95.21`、通过率 `76.67%`。
   - **调参依据：** `Top-K` 不可轻易砍到 `20`（会直接导致 `mix` 的图谱实体漏召，`Recall` 跌至 `0.9333`、通过率跌至 `53.33%`）；`Chunk Top-K` 设为 `8` 是精度与延迟（`8.73s` vs `Chunk=20` 的 `15.90s`）的最佳甜点。
2. **极速低成本备选（纯向量场景）：`naive` + `Rerank ON` + `Chunk Top-K=5~8` + 简洁 `user_prompt`**
   - 实测表现：均耗时 `5.74s ~ 6.69s`，综合分 `92.8 ~ 93.1`。适合对延迟极其敏感、无需跨文档图谱关联的简单问答。

## Phase 验证（每个 Task 完成后）

<!-- 每个 Task 完成时在这里追加一条，附带 sshmy2 实测输出 -->

## Final 验证（4 级生产流水线）

### Level 1: 基础单元与隔离测试
- [ ] `git status --porcelain lightrag/` 为空（保持上游核心 0 侵入）

### Level 2: 平台 FastMCP 契约兼容性
- [ ] `uv run python verify_8_tools_live.py` 实测通过

### Level 3: 双轨服务健康度与端到端
- [ ] WebUI 原生探活：`curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 200
- [ ] 三组对照实验与推荐值验证全部基于 `POST /ops/evaluation/query` 实测完成

### Level 4: 守护与进程稳定性
- [ ] `systemctl status rag-service` 与 `systemctl status rag-webui` 状态为 active (running)

### 最终结论
<!-- done / partial / blocked / deferred，说明原因 -->
