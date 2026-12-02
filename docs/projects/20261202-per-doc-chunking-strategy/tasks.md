# 任务列表

## 进度追踪

| Task | 状态 | 负责环境 |
|---|---|---|
| Task 1.1: 宿主机 `.env` `LIGHTRAG_PARSER` 按后缀策略路由配置与校验 | [x] 已完成 | sshmy2 |
| Task 1.2: `run_lightrag_webui_server.py` 新增 `/ops/documents/upload` 外挂选策上传端点 | [x] 已完成 | sshmy2 |
| Task 1.3: `lightrag_webui` 上传弹窗接入切分策略选择器与策略徽章展示 | [x] 已完成 | sshmy2 |
| Task 1.4: `gateway_mcp_server.py` + `ingest_service.py` 完整跨机闭环与一文一策入库 | [x] 已完成 | sshmy2 |
| Task 1.5: 老文档按新策略重建（Re-chunk）闭环与全量单测回归 | [x] 已完成 | sshmy2 |
| Task 1.6: `sshmy2` 双轨服务重启与 4 级生产验收 | [x] 已完成 | sshmy2 |

---

## 任务详情

### Task 1.1: 宿主机 `.env` `LIGHTRAG_PARSER` 按后缀策略路由配置与校验
- **改动内容：**
  1. 梳理并更新 `sshmy2` `.env` 及 `.env.multimodal.example` 中的 `LIGHTRAG_PARSER` 规则，按文档类型分配切分策略且保留多模态解析标志（如 `pdf:mineru-iP;docx:mineru-iP;pptx:mineru-iP;xlsx:mineru-iF;md:native-R;txt:legacy-F`）；
  2. 检查并按需补充 `CHUNK_P_SIZE`、`CHUNK_R_SIZE`、`CHUNK_F_SIZE` 等环境变量默认值。
- **代码位置：** `.env`（宿主机现场）、`.env.multimodal.example`
- **预期结果：** 执行 `validate_parser_routing_config()` 0 报错，各后缀正确解析出对应 `engine` 与 `process_options`（不再丢失 `i` 标志）。
- **验证项：** `uv run python -c "from dotenv import load_dotenv; load_dotenv(); from lightrag.parser.routing import validate_parser_routing_config, resolve_parser_directives; validate_parser_routing_config(); print(resolve_parser_directives('a.pdf'), resolve_parser_directives('b.md'), resolve_parser_directives('c.txt'))"`
- **状态：** `[x]` 已完成

---

### Task 1.2: `run_lightrag_webui_server.py` 新增 `/ops/documents/upload` 外挂选策上传端点
- **改动内容：**
  1. 在 `run_lightrag_webui_server.py` 的 `ops_router` 新增 `POST /ops/documents/upload`（复用当前多租户 `DynamicTenantRagProxy`、租户上下文、文件名安全校验与重名冲突校验）；
  2. 接收 `file: UploadFile`、可选 `chunk_strategy: str = "auto"`（支持 `auto`/`F`/`R`/`V`/`P`）及可选 `chunk_params: str`（JSON 字符串，允许覆盖 `chunk_token_size`、`chunk_overlap_token_size`、`drop_references`）；
  3. 当 `chunk_strategy != "auto"` 时，保留 `resolve_parser_directives` 解析出的 `engine`、`engine_params` 及 `i/t/e/!` 标志，仅替换切分策略字符（`F/R/V/P`）并校验 `overlap < size` 与 `V` 策略无 `overlap`，随后调用 `rag.apipeline_enqueue_documents`（`docs_format="pending_parse"`）+ `rag.apipeline_process_enqueue_documents()` 入库。
- **代码位置：** `run_lightrag_webui_server.py` → `ops_router`
- **预期结果：** 0 行修改 `lightrag/api/routers/document_routes.py`，即可通过表单显式指定切分策略与参数，同时保留图像/表格多模态解析能力。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_webui_chunking_upload.py -v`
- **状态：** `[x]` 已完成

---

### Task 1.3: `lightrag_webui` 上传弹窗接入切分策略选择器与策略徽章展示
- **改动内容：**
  1. 在 `lightrag_webui/src/api/lightrag.ts` 新增带切分策略与参数传递的上传方法（对接 `/ops/documents/upload`）；
  2. 在 `lightrag_webui/src/components/documents/UploadDocumentsDialog.tsx` 增加「切分策略」选择器（`自动 (按文件类型规则)` / `段落语义 (P)` / `递归字符 (R)` / `语义向量 (V)` / `固定 Token (F)`）及可折叠的高级参数面板（按所选策略动态展示有效参数并做前端前置校验）；
  3. 在文档列表（`DocumentManager`）读取 `metadata.process_options`，用简洁徽章展示每篇文档实际生效的切分策略（如 `P · 段落语义`、`R · 递归字符`、`F · 固定块`），并补充多语言文案（`zh.json` / `en.json`）。
- **代码位置：** `lightrag_webui/src/api/lightrag.ts`、`lightrag_webui/src/components/documents/UploadDocumentsDialog.tsx`、`lightrag_webui/src/features/DocumentManager.tsx`
- **预期结果：** 用户可在 WebUI 上传时一文一策指定切分策略，并在文档列表清晰看到每篇文档的切分策略快照，前端单测与构建 0 报错。
- **验证项：** `cd lightrag_webui && bunx tsc --noEmit && bun test && bun run lint && bun run build:bun`
- **状态：** `[x]` 已完成

---

### Task 1.4: `gateway_mcp_server.py` + `ingest_service.py` 完整跨机闭环与一文一策入库
- **改动内容：**
  1. 在 `gateway_mcp_server.py` 实现 `PUT /internal/knowledge/uploads/{request_id}` 与 `GET /internal/knowledge/uploads/{request_id}`：校验 Bearer Scope、`X-Knowledge-Operation-Grant` HMAC-SHA256 签名（使用 `KNOWLEDGE_AUTHORIZATION_SECRET`）与过期时间、`X-Knowledge-File-Ref` 元数据及文件字节长度 / SHA-256 一致性，落盘至 `staged_uploads/` 并返回 `{"upload_id": "ku_<32hex>"}`；`GET` 端点幂等返回回执；
  2. `mcp_submit_project_knowledge_document(file_ref)` 签名保持 100% 向后兼容，从 HTTP Header 读取 `X-Knowledge-Upload-ID` 关联真实暂存文件；
  3. 在 `ingest_service.py` 的 `KnowledgeIngestService._process_document_job` 中支持双模：有暂存文件时将原件落入 `managed_assets/` 与 `cand_dir/inputs/`，走 `resolve_parser_directives` + `apipeline_enqueue_documents(docs_format="pending_parse", ...)` + `apipeline_process_enqueue_documents()` 完成真实解析与按文选策，并在 `ingest_jobs` 记录 `kd_xxx ↔ internal_doc_id` 映射以贯通状态查询与安全删除；无暂存文件时平滑兼容既有 `file_ref` 契约测试并走 `apipeline_enqueue_documents` 策略路由。
- **代码位置：** `gateway_mcp_server.py`、`ingest_service.py`
- **预期结果：** `sshmy1` 无需修改任何代码即可跨机推送真实文档至 `sshmy2` 完成解析、一文一策切分与 CAS 原子发布，既有单测 100% 通过。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_ingest_pipeline.py tests/test_fastmcp_gateway.py tests/test_cross_machine_ingest.py -v`
- **状态：** `[x]` 已完成

---

### Task 1.5: 老文档按新策略重建（Re-chunk）闭环与全量单测回归
- **改动内容：**
  1. 针对已入库的老文档，在 `run_lightrag_webui_server.py` 增加 `POST /ops/documents/rechunk`（校验原文件是否存在于当前工作区 `inputs` 目录：存在则先删除旧 `doc_id` 记录再按新 `chunk_strategy` / `chunk_params` 重新入队解析；不存在则明确返回 `source_file_not_found` 提示用户重新上传）；
  2. 在 `lightrag_webui` 文档行操作区提供「重新切分」按钮或引导弹窗；
  3. 编写覆盖“不同策略同库混用”、“老文档删除/重切更新 `full_docs.process_options`”、“`LIGHTRAG_PARSER` 与前端策略合并保留 `i` 标志”的完整单元测试。
- **代码位置：** `run_lightrag_webui_server.py`、`lightrag_webui/src/features/DocumentManager.tsx`、`tests/test_webui_chunking_upload.py`
- **预期结果：** 用户对新文档、老文档均可控切换切分策略，无静默失败或假热更新误导。
- **验证项：** `uv run --with pytest --with pytest-asyncio pytest tests/test_webui_chunking_upload.py tests/test_ingest_pipeline.py -v`
- **状态：** `[x]` 已完成

---

### Task 1.6: `sshmy2` 双轨服务重启与 4 级生产验收
- **改动内容：**
  1. 在 `sshmy2` 构建最新 `lightrag_webui` 产物，重启 `rag-service` (8001) 与 `rag-webui` (9621)；
  2. 检查 `git status --porcelain lightrag/` 确保核心库 0 侵入；
  3. 执行 4 级生产流水线验证并实测同一项目下分别用 `P`、`R`、`F` 上传 3 份测试文档后的 `full_docs` 快照与检索结果。
- **代码位置：** `sshmy2` 生产环境验收（无业务逻辑代码改动）
- **预期结果：** 双轨服务 active (running)，同一知识库内多策略文档共存且各自按预期切分、可检索。
- **验证项：** `sudo systemctl restart rag-service rag-webui && uv run python verify_8_tools_live.py`
- **状态：** `[x]` 已完成
