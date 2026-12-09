# LightRAG 项目待优化与演进清单 (Optimization Backlog)

> 本文档集中记录当前项目已识别但尚未实现的架构优化点、功能增强项与技术债，便于后续检索与排期落地。
> 遵循 `AGENTS.md` 原则：所有后续优化实现均需保持对上游 `lightrag/` 核心源码 **0 侵入**，并在 `sshmy2` 宿主机完成验证。

---

## 索引总览

| 编号 | 优化项 | 所属模块 | 优先级 | 当前状态 | 记录时间 |
|---|---|---|---|---|---|
| OPT-001 | 知识库自定义元数据（Metadata）过滤 | `gateway_mcp_server.py` / `ingest_service.py` | 中 | 待实现 (`TODO`) | 2026-12-03 |
| OPT-002 | 企业级中台外挂 API（文件夹树、会话持久化、资产大盘） | `run_lightrag_webui_server.py` / `lightrag_webui/` | 中 | 待实现 (`TODO`) | 2026-12-03 |
| OPT-003 | PostgreSQL 多工作区物理分区 / 局部索引 | `lightrag/kg/postgres_impl.py`（设计评估） | 低 | 已延后 (`Deferred`) | 2026-12-03 |
| OPT-004 | MultiHop-RAG 全量多模式打擂与 MLflow 同步 | `evaluation/`（`sshmy2` 现场执行） | 低 | 待触发 (`Pending`) | 2026-12-03 |
| OPT-005 | 对比试验台补全实体/关系词元上限与全局提示词控制参数 | `EvaluationStudio.tsx` / `evaluation/` / `run_lightrag_webui_server.py` | 中 | 待实现 (`TODO`) | 2026-12-09 |

---

## 详细条目

### [OPT-001] 知识库自定义元数据（Metadata）过滤

- **状态**：`TODO`（待实现）
- **背景与现状**：
  1. 当前 MCP 网关（`gateway_mcp_server.py`）已支持 **租户/项目级物理隔离**（`tenant_id` / `project_id`）以及 **按文档 ID 过滤**（`mcp_query_project_knowledge` 的 `document_ids` 参数）。
  2. 现状局限：
     - 尚未支持为文档绑定任意业务元数据标签（例如 `department`、`year`、`security_level`、`tags` 等 Key-Value 属性）。
     - 现有的 `document_ids` 过滤是在 `rag.aquery_data(...)` 召回分块后，在网关层循环剔除不匹配分块的**后置过滤（Post-filtering）**，而非底层检索阶段的前置过滤（Pre-filtering）；当 `top_k` 受限于 8 条时，后置过滤可能导致有效命中条数进一步缩水或无命中。
- **目标能力**：
  1. **入库侧**：在 `mcp_submit_project_knowledge_document`（及 `ingest_service.py` / 文档元数据存储）支持接收并持久化文档级自定义元数据（注意需与 `validate_file_ref` 的严格契约解耦或版本演进，避免破坏现有 6 字段校验）。
  2. **检索侧**：在 `mcp_query_project_knowledge` 扩展结构化 `filters` 参数，支持按业务元数据字段进行精准过滤。
  3. **过滤策略优化**：评估在不修改 `lightrag/` 上游核心源码的前提下，如何结合外挂索引映射或前置扩大召回池，缓解后置过滤带来的召回截断问题。
- **相关文件**：
  - `gateway_mcp_server.py`（`mcp_query_project_knowledge`、`mcp_submit_project_knowledge_document`）
  - `ingest_service.py`（`validate_file_ref`、`IngestJobTracker`）

---

### [OPT-002] 企业级中台外挂 API 与未落地能力（文件夹树、会话持久化、资产大盘）

- **状态**：`TODO`（仅规划，未编码实现）
- **来源文档**：`docs/projects/20261017-enterprise-rag-platform-rearchitecture/README.md`
- **缺失项**：
  1. `/ops/folders`：文档文件夹树形目录与业务标签元数据接口（支持文档拖拽归类，与 `OPT-001` 元数据过滤可协同设计）。
  2. `/ops/sessions`：服务端多会话持久化管理接口（会话创建、历史树形归档、重命名与跨刷新恢复）。
  3. `/ops/metrics/overview`：知识库资产概览大盘接口（实体/关系/切片总量、存储占用、高频核心实体与热词看板）。
- **相关文件**：
  - `run_lightrag_webui_server.py`（`ops_router`）
  - `lightrag_webui/src/`

---

### [OPT-003] PostgreSQL 多工作区物理分区 / 局部索引

- **状态**：`Deferred`（已延后）
- **来源文档**：`docs/design/PgVectorFilteredSearch.md`
- **背景与现状**：
  - 当前多工作区共享同一张 PostgreSQL 向量表时，使用 `SET LOCAL hnsw.iterative_scan = strict_order` 缓解全局 ANN 索引配合 `workspace` 过滤导致的 0 行/召回不足问题。
  - 按 `workspace` 物理分区或为每个工作区建局部索引（per-workspace partial index）因需要按工作区动态执行 DDL，维护成本高，目前被标记为延后（Deferred）。
- **备注**：若未来使用 PG 存储且多工作区规模极大、大小租户混部严重时再评估启用或切换至 Qdrant tenant index。

---

### [OPT-004] MultiHop-RAG 全量多模式打擂与 MLflow 同步

- **状态**：`Pending`（待按需触发）
- **来源文档**：`docs/projects/20261116-multihop-rag-and-rgb-en-integration/tasks.md`（Task 4.1 / Task 4.2）
- **背景与现状**：
  - MultiHop-RAG 129 篇语料与题库已在 `sshmy2` 的 `eval_multihop` 工作区完成物理建库且就绪度 100% 绿灯。
  - 尚未在 `sshmy2` 现场执行全量 `Mix vs Naive` 多跳打擂并将完整结果同步至 MLflow 大盘（`sshmy1:9128`）做量化验收。
---
### [OPT-005] 对比试验台补全实体/关系词元上限与全局提示词控制参数
- **状态**：`TODO`（待实现）
- **背景与现状**：
  1. 当前单轮问答工作台（`QuerySettings.tsx`）已支持完整参数调节，而对比试验台（`EvaluationStudio.tsx`）目前已接入 `matrix_mode`、`top_k`、`chunk_top_k`、`enable_rerank` / `matrix_rerank`、`user_prompt` 与 `max_total_tokens`。
  2. 以下 3 个检索与生成控制参数目前在评测前后端链路（`MatrixRunRequest`、`evaluation/runner.py`、`evaluation/query_client.py`）尚未接入，仍沿用 LightRAG 服务端默认值：
     - `max_entity_tokens`（实体词元数上限）
     - `max_relation_tokens`（关系词元数上限）
     - `disable_user_prompt_prefix`（忽略全局提示词前缀）
- **目标能力**：
  1. 在 `run_lightrag_webui_server.py` 的 `MatrixRunRequest`、`evaluation/runner.py`、`evaluation/deepeval_matrix_runner.py` 与 `evaluation/query_client.py` 中补充接收与透传上述 3 个参数。
  2. 在 `EvaluationStudio.tsx` 矩阵打擂配置面板补充对应 UI 控件，支持多参数消融对比实验。
- **相关文件**：
  - `lightrag_webui/src/features/evaluation/EvaluationStudio.tsx`
  - `run_lightrag_webui_server.py`（`MatrixRunRequest` / `_run_matrix_evaluation_bg`）
  - `evaluation/runner.py`、`evaluation/deepeval_matrix_runner.py`、`evaluation/query_client.py`
