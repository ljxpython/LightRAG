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
| OPT-006 | 修复 MCP 网关与 REST 接口无 Token 时 URL Query Param 绕过鉴权漏洞 | `gateway_mcp_server.py` | 高 | 待修复 (`TODO`) | 2026-12-26 |
| OPT-007 | 移除 `telemetry_tracer.py` 硬编码 MLflow 地址与默认兜底凭据并轮换密钥 | `telemetry_tracer.py` | 高 | 待修复 (`TODO`) | 2026-12-26 |
| OPT-008 | 修复任务查询接口缺失租户/项目归属校验与 REST 鉴权漏洞 | `gateway_mcp_server.py` / `ingest_service.py` | 高 | 待修复 (`TODO`) | 2026-12-26 |
| OPT-009 | 统一 `capabilities` 与 `validate_file_ref` 文件上限、修正文档列表全量切片与 ID 口径 | `gateway_mcp_server.py` / `ingest_service.py` | 中 | 待优化 (`TODO`) | 2026-12-26 |
| OPT-010 | 收紧查询超长静默兜底与 REST 分页参数校验 | `gateway_mcp_server.py` | 低 | 待优化 (`TODO`) | 2026-12-26 |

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

---

### [OPT-006] 修复 MCP 网关与 REST 接口无 Token 时 URL Query Param 绕过鉴权漏洞

- **状态**：`TODO`（待修复 · 高优先级安全项）
- **背景与证据**：
  1. 在 `gateway_mcp_server.py` 中，以下三处均在 Bearer Token 缺失或校验失败时直接回退读取 URL 查询参数（`tenant_id` / `project_id`）并构造 `KnowledgeScope`：
     - `ScopeExtractorMiddleware.dispatch`（L90）
     - `create_mcp_server` 内的 `_get_current_scope()`（L305）
     - `_resolve_scope_from_request()`（L776）
  2. 后果：任何能访问网关端口（`8001`）的调用方只需不带 Token 并在 URL 拼接 `?tenant_id=<t>&project_id=<p>` 即可绕过 Bearer 鉴权，读取或操作目标租户/项目知识库，甚至触发 `save_project_meta()` 写入项目元数据。
- **优化建议**：
  1. 默认采用 Fail-Closed：无有效 Bearer Token（静态映射或动态 HS256 JWT）时一律拒绝（REST 返回 `401`，MCP 抛 `ToolError("knowledge_scope_missing")`）。
  2. 仅在显式配置环境变量 `KNOWLEDGE_MCP_ALLOW_QUERY_SCOPE=true`（仅限本地联调）时才允许 query param 回退，并打印显著 warning 日志。
  3. 对齐加固 `tests/test_mcp_gateway_hardening.py`，补充「无 Token + 带 `tenant_id/project_id` query param 必须被拒绝」的单测。
- **相关文件**：`gateway_mcp_server.py`、`auth_middleware.py`、`tests/test_mcp_gateway_hardening.py`

---

### [OPT-007] 移除 `telemetry_tracer.py` 硬编码 MLflow 地址与默认兜底凭据

- **状态**：`TODO`（待修复 · 高优先级安全项）
- **背景与证据**：
  1. `telemetry_tracer.py` 中 `MLFLOW_TRACING_ENABLED` 默认为 `"true"`（L22），`MLFLOW_TRACKING_URI` 硬编码了远端服务地址（L27）。
  2. 代码 L48-52 硬编码了默认的 `MLFLOW_TRACKING_USERNAME` 与 `MLFLOW_TRACKING_PASSWORD` 兜底值（本文档已脱敏，不复写明文）。
  3. 后果：存在凭据泄露与代码外泄风险，且在未配置环境变量的本地/测试环境中会默认尝试连接远端 MLflow。
- **优化建议**：
  1. 移除源码中的硬编码远端地址与默认账号密码；凭据一律仅从环境变量/私密 `.env` 注入，缺失时自动降级关闭 Tracing。
  2. 将 `MLFLOW_TRACING_ENABLED` 默认值改为 `"false"`，仅生产/指定环境显式开启。
  3. 在远端 MLflow 侧轮换已入库的 `evalflow-service` 密码，并按需清理 Git 历史敏感提交（须用户确认）。
- **相关文件**：`telemetry_tracer.py`

---

### [OPT-008] 修复任务查询接口缺失租户/项目归属校验与 REST 鉴权漏洞

- **状态**：`TODO`（待修复 · 高优先级安全项）
- **背景与证据**：
  1. `mcp_get_project_knowledge_ingest_job(job_id)`（`gateway_mcp_server.py` L649）未调用 `_get_current_scope()`，直接按 `job_id` 查询返回任务详情。
  2. REST 路由 `GET /internal/knowledge/jobs/{job_id}`（`get_single_job_route`，L957）未调用 `_resolve_scope_from_request(req)`，也未校验任务所属 `tenant_id` / `project_id`。
  3. `IngestJobTracker.get_job(job_id)` 仅按主键查库，无 scope 条件。
- **优化建议**：
  1. MCP 工具与 REST 路由统一先解析并强制校验当前 `scope`。
  2. `IngestJobTracker.get_job(job_id)` 增加可选/必填的 `tenant_id`、`project_id` 过滤条件（或在返回前强校验归属，不匹配统一返回 `not_found` / `job_not_found`，防止跨租户探测）。
- **相关文件**：`gateway_mcp_server.py`、`ingest_service.py`、`tests/test_mcp_gateway_hardening.py`

---

### [OPT-009] 统一上传大小口径、修正文档列表分页与 ID 映射一致性

- **状态**：`TODO`（待优化）
- **背景与证据**：
  1. **大小上限不一致**：`get_capabilities_route` 返回 `"max_file_bytes": 20 * 1024 * 1024`（`gateway_mcp_server.py` L867），而 `ingest_service.py` `validate_file_ref()` 默认上限为 `50 * 1024**2`（L74）。
  2. **REST 文档列表内存分页**：`get_documents_route`（L888）固定请求 `page_size=1000` 再内存切片 `[offset : offset + limit]`，文档超 1000 篇时结果截断且存在多余开销。
  3. **临时 ID 契约不一致**：当 `doc_status` 返回为空而回退扫描 `managed_assets` 时（L533、L928），使用 `uuid.uuid5(uuid.NAMESPACE_DNS, f.name)` 生成 `kd_*`，与 `ingest_service.py` 基于文件 `sha256[:32]` 生成的 `document_id` 不一致，容易造成前后端/平台状态查询失配。
  4. **后置过滤漏召回**（与 `OPT-001` 关联）：`document_ids` 过滤在 `aquery_data()` 之后内存丢弃，而非底层检索前置过滤；扩池仍受限于 `min(64, max(top_k*6, 40))`。
- **优化建议**：
  1. 抽取统一常量/环境变量 `KNOWLEDGE_MAX_FILE_BYTES`，由 `capabilities` 与 `validate_file_ref` 共用。
  2. 文档列表改为真实数据库/存储分页查询，避免硬编码 `page_size=1000`。
  3. `managed_assets` 回退生成 `document_id` 优先计算内容 sha256 或复用 `tracker` 映射，确保幂等一致。
- **相关文件**：`gateway_mcp_server.py`、`ingest_service.py`

---

### [OPT-010] 收紧查询超长静默兜底与 REST 分页参数校验

- **状态**：`TODO`（待优化）
- **背景与证据**：
  1. `mcp_query_project_knowledge` 将 `len(query) > 2000` 与空查询一并静默返回 `{"status": "no_hit", "sources": []}`，调用方无法区分「知识库未命中」和「提问超长被截拒」。
  2. `get_documents_route`、`get_jobs_route`、`get_graph_route` 直接对 query param 执行 `int(...)`，传入非整数字符串时可能直接触发 500。
  3. `get_capabilities_route` 的 `supported_mime_types` 仅列出 5 种 MIME，而 `ingest_service.py` 的 `MIME_EXT` 实际支持 12 种（含 `csv`/`html`/`json`/`xlsx`/`xls`/`png`/`jpeg`），易误导上层平台预检。
- **优化建议**：
  1. 对 `len(query) > 2000` 返回明确错误码（如 `ToolError("query_too_long")` 或契约允许的错误响应）。
  2. 封装统一整数解析校验函数，非法分页参数返回 `400`。
  3. `capabilities.supported_mime_types` 直接从 `sorted(MIME_EXT.keys())` 派生，保证单一真源。
- **相关文件**：`gateway_mcp_server.py`、`ingest_service.py`
