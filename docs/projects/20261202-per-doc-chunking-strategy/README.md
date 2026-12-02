# 按文档动态路由切分策略与双轨选策落地 (Per-Document Chunking Strategy)

- **时间：** 2026-12-02
- **目标：** 在保持 `lightrag/` 官方核心 0 侵入和 `ai-agent-platform` 平台端 0 代码改动的前提下，打通 LightRAG 底层 5 种切分策略（`F`/`R`/`V`/`P`/`C`）在生产双轨（WebUI 9621 人工选策上传 + FastMCP 8001 网关动态入库 + `.env` 默认规则路由）的完整链路，并明确已入库老文档的重切重建闭环。
- **影响模块：**
  - `.env`（宿主机 `LIGHTRAG_PARSER` 路由规则与 `CHUNK_*` 策略默认参数）
  - `run_lightrag_webui_server.py`（外挂 `/ops/documents/upload` 或上传路由拦截，支持显式 `chunk_strategy` / `chunk_params` 且保留 `LIGHTRAG_PARSER` 的 `i/t/e` 多模态标志；可选提供 `/ops/documents/rechunk` 重切入口）
  - `lightrag_webui/src/components/documents/UploadDocumentsDialog.tsx`、`lightrag_webui/src/api/lightrag.ts`（上传弹窗新增切分策略选择器与参数面板，文档列表透出当前切分策略标签）
  - `ingest_service.py`（`KnowledgeIngestService._process_document_job` 告别写死 `ainsert(doc_text)` 的 `F` 路径，改为 `resolve_parser_directives` + `apipeline_enqueue_documents` + `apipeline_process_enqueue_documents`）
  - `tests/`（新增切分路由单测、WebUI 上传代理单测与网关入库策略验证）
- **状态：** 已完成（done）

## 核心承诺
- **平台端改动：** 0 行代码修改（完全兼容 FastMCP `mcp_submit_project_knowledge_document(file_ref)` 既有签名与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 官方核心源码及 `lightrag/api/routers/document_routes.py` 保持纯净零修改，可随时无缝升级上游）
- **真实环境必须可复现：** 所有修改与验收以 `sshmy2`（Ubuntu 24.04）宿主机现场执行为准

## 现状核实与关键修正

通过核查仓库实际代码，确认以下事实与约束：
1. **底层能力已完备（`lightrag/parser/routing.py` & `lightrag/pipeline.py`）**：
   - `_CHUNK_STRATEGY_KEYS` 原生支持 `F` (`fixed_token`)、`R` (`recursive_character`)、`V` (`semantic_vector`)、`P` (`paragraph_semantic`)、`C` (`custom`)。
   - 每个文档的 `process_options` 与 `chunk_options` 按 `doc_id` 独立快照保存在 `full_docs` 中，**新入库文档支持一文一策混用**；**已入库老文档不支持热改**，必须删除重传或重建。
2. **当前生产规则隐患与纠正**：
   - 本项目生产环境使用 `mineru`、`image_vlm`、`native`、`legacy`（见 `.env.multimodal.example`），**未部署 Docling 服务不可盲目写 `docling-P`**，否则 `resolve_parser_directives` 会因缺少 `DOCLING_ENDPOINT` 校验直接报错拒收。
   - `.env.multimodal.example` 中 `LIGHTRAG_PARSER` 目前仅配置了 `pdf:mineru-i;docx:mineru-i...`（未显式带 `F/R/V/P`），因此默认落回 `F`。
   - 官方 `resolve_parser_directives` 对文件名 Hint 采用**整串覆盖**规则（`options_str = hinted_options or rule_options`）：若只传 `report.[-P].pdf` 走官方 `/documents/upload`，会覆盖掉 `LIGHTRAG_PARSER` 里给 `.pdf` 配的 `i`（图像 VLM 解析）标志，导致插图解析丢失！
3. **双轨业务缺口**：
   - **WebUI（9621）**：`UploadDocumentsDialog.tsx` 与 `lightrag.ts` 的 `uploadDocument` 仅上传 `file`，未暴露切分策略与参数选项。
   - **FastMCP 网关（8001）**：`ingest_service.py` 中 `_process_document_job` 目前调用 `candidate_rag.ainsert(doc_text)`，既锁死在 `F` 策略，也未走 `apipeline_enqueue_documents` 的策略路由。

## 方案概述

采用**“配置默认兜底 + WebUI 外挂选策 + 网关按文路由”**三层解耦方案，全程 0 侵入 `lightrag/`：

1. **第一层：环境变量按格式自动分流（即时生效，0 代码改动）**
   - 在 `sshmy2` `.env` 中完善 `LIGHTRAG_PARSER`，按文件后缀默认绑定切分策略并保留多模态选项（例如：`pdf:mineru-iP;docx:mineru-iP;pptx:mineru-iP;md:native-R;txt:legacy-F`），并通过 `validate_parser_routing_config()` 启动期自检。
2. **第二层：WebUI（9621）外挂选策上传与展示闭环**
   - **后端外挂代理（`run_lightrag_webui_server.py`）**：新增 `/ops/documents/upload`（复用当前多租户 `DynamicTenantRagProxy` 与 `global_args` 校验逻辑），接收 `file` + 可选 `chunk_strategy`（`auto`/`F`/`R`/`V`/`P`）+ 可选 `chunk_params`（`chunk_token_size`、`chunk_overlap_token_size`、`drop_references`）。
     - 当 `chunk_strategy == "auto"` 时完全沿用 `resolve_parser_directives`（文件名 Hint > `LIGHTRAG_PARSER`）；
     - 当用户显式选定策略时，自动将 `process_options` 与 `LIGHTRAG_PARSER` 的 `i/t/e` 多模态标志合并（不丢失图像/表格/公式解析），组装合法 `chunk_options` 快照后直接入队 `apipeline_enqueue_documents` + `apipeline_process_enqueue_documents`（或安全注入完整 Hint）。
   - **前端选策 UI（`lightrag_webui/src/`）**：在 `UploadDocumentsDialog.tsx` 增加切分策略下拉框与策略级参数高级折叠区（自动隐藏不适用的参数，如 `V` 策略无 overlap），在文档列表展示每篇文档的 `process_options` 策略徽章（读自 `doc_status.metadata.process_options`）。
3. **第三层：FastMCP 网关（8001）完整跨机闭环与一文一策入库 + 老文档重切**
   - **跨机暂存端点（`gateway_mcp_server.py`）**：针对 `sshmy1`（平台）与 `sshmy2`（LightRAG）跨机部署，0 改动对齐 `runtime-service` 既有的 `PUT /internal/knowledge/uploads/{request_id}` 字节推流协议与 `GET /internal/knowledge/uploads/{request_id}` 幂等回执兜底：校验 Bearer Scope、`X-Knowledge-Operation-Grant`（HMAC-SHA256 验签）及接收字节长度 / SHA-256 完整性后暂存至 `staged_uploads/` 并返回 `ku_<32位hex>`；`mcp_submit_project_knowledge_document` 从请求头读取 `X-Knowledge-Upload-ID` 绑定真实文件字节。
   - **`ingest_service.py` 真实解析与策略入库**：当存在暂存文件时，留存原件至 `managed_assets/` 并调用 `resolve_parser_directives` 匹配引擎（`mineru-iP`/`native-R`/`image_vlm` 等）与 `process_options`/`chunk_options`，通过 `apipeline_enqueue_documents(..., docs_format="pending_parse")` + `apipeline_process_enqueue_documents()` 完成真实图文解析、一文一策切分与 CAS 原子发布，同时在 `ingest_jobs` 维护平台 `kd_xxx` 与 LightRAG 内部 `doc_id` 的映射；无暂存文件时平滑兼容纯 `file_ref` 契约单测。
   - **老文档重切（Re-ingest）**：在 `run_lightrag_webui_server.py` 提供 `/ops/documents/rechunk`（删除旧记录并按新策略重入队），无源文件时明确提示重新上传。
