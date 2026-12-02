# 验证记录

## Phase 验证（每个 Task 完成后）

- **Task 1.1 (`sshmy2` 实测通过 2026-12-02):** 更新 `.env` 与 `.env.multimodal.example` 中 `LIGHTRAG_PARSER` 为 `...pdf:mineru-iP;docx:mineru-iP;pptx:mineru-iP;xlsx:mineru-iF;md:native-R;mdx:legacy-R;txt:legacy-F`。执行 `validate_parser_routing_config()` 0 报错，`resolve_parser_directives` 验证 `.pdf/.docx/.pptx -> mineru-iP`、`.xlsx -> mineru-iF`、`.md -> native-R`、`.txt -> legacy-F`、`.png -> image_vlm`。
- **Task 1.2 (`sshmy2` 实测通过 2026-12-02):** 新增 `chunking_routing.py` 与 `run_lightrag_webui_server.py` 的 `POST /ops/documents/upload`，保留 `LIGHTRAG_PARSER` 的 `i/t/e` 多模态标志并通过独立租户目录解析源文件。在 `sshmy2` 运行 `uv run --with pytest --with pytest-asyncio pytest tests/test_webui_chunking_upload.py -v` 结果：`4 passed in 1.10s`。
- **Task 1.3 (`sshmy2` 实测通过 2026-12-02):** 改造 `lightrag_webui/src/api/lightrag.ts`、`UploadDocumentsDialog.tsx` 与 `DocumentManager.tsx`，新增切分策略选择器（`auto/P/R/V/F`）、动态高级参数校验及列表策略徽章。在 `sshmy2` 验证修改文件 `tsc --noEmit` 0 报错，新增单测 `UploadDocumentsDialog.chunking.test.tsx` `2 pass, 0 fail`，`bun run build:bun` 构建成功（2.96s，首包审计通过）。
- **Task 1.4 (`sshmy2` 实测通过 2026-12-02):** 在 `gateway_mcp_server.py` 新增 `PUT/GET /internal/knowledge/uploads/{request_id}` 跨机暂存与 HMAC-SHA256 Grant 验签，`mcp_submit_project_knowledge_document` 读取 `X-Knowledge-Upload-ID` 并规范化 `_Source.document_id`（`^kd_[a-f0-9]{32}$`）；改造 `ingest_service.py` 走 `resolve_upload_chunking_directives` + `apipeline_enqueue_documents` + `apipeline_process_enqueue_documents()` 并维护 `kd_xxx ↔ internal_doc_id` 映射。在 `sshmy2` 运行 `pytest tests/test_ingest_pipeline.py tests/test_fastmcp_gateway.py tests/test_cross_machine_ingest.py -v` 结果：`7 passed in 6.33s`。
- **Task 1.5 (`sshmy2` 实测通过 2026-12-02):** 在 `run_lightrag_webui_server.py` 新增 `POST /ops/documents/rechunk`（先校验策略与源文件存在性，再删除旧记录并按新策略重入队）；在 `DocumentManager.tsx` 新增「更换切分策略并重建索引」弹窗按钮；`bun run build:bun` 构建成功（2.02s），Python 全套单测 `pytest tests/test_webui_chunking_upload.py tests/test_ingest_pipeline.py tests/test_fastmcp_gateway.py tests/test_cross_machine_ingest.py -v` 结果：`12 passed in 5.17s`。
- **Task 1.6 (`sshmy2` 实测通过 2026-12-02):** 重启 `rag-service` 与 `rag-webui`，`git status --porcelain lightrag/` 为空（0 行）；`curl -sI http://127.0.0.1:9621/webui/` 返回 `HTTP/1.1 200 OK`；`/openapi.json` 验证 `/ops/documents/upload` 与 `/ops/documents/rechunk` 已注册；`verify_8_tools_live.py` 全部 8 工具实测通过；8 个核心测试文件 `29 passed in 9.66s`。

## Final 验证（4 级生产流水线）

### Level 0: 上游零侵入与平台零改动红线检查
- [x] `git status --porcelain lightrag/` 输出为空（`lightrag/` 官方源码 0 侵入）
- [x] `ai-agent-platform` 仓未修改任何一行代码

### Level 1: 基础单元与隔离测试
- [x] `uv run --with pytest --with pytest-asyncio pytest tests/test_webui_chunking_upload.py tests/test_cross_machine_ingest.py tests/test_ingest_pipeline.py tests/test_fastmcp_gateway.py tests/test_mcp_expanded_suite.py tests/test_lease_manager.py tests/test_locator_multiformat.py tests/test_rerank_integration.py -v`：`29 passed, 2 warnings in 9.66s`
- [x] `cd lightrag_webui && bun test src/components/documents/UploadDocumentsDialog.chunking.test.tsx && bun run build:bun`：`2 pass, 0 fail`，构建成功（2.02s）

### Level 2: 平台 FastMCP 契约兼容性
- [x] `uv run python verify_8_tools_live.py` 实测通过：`ALL 8 TOOLS VERIFIED SUCCESSFULLY ON PRODUCTION GATEWAY!`

### Level 3: 双轨服务健康度与端到端
- [x] WebUI 原生探活：`curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 `HTTP/1.1 200 OK`
- [x] OpenAPI 路由检查：`http://127.0.0.1:9621/openapi.json` 包含 `/ops/documents/upload` 与 `/ops/documents/rechunk`
- [x] FastMCP 网关探活：`http://127.0.0.1:8001/internal/knowledge/capabilities` 返回 200 JSON

### Level 4: 守护与进程稳定性
- [x] `systemctl is-active rag-service rag-webui` 均为 `active`

### 最终结论
`done` — 全部 6 个 Task 与 4 级生产流水线在 `sshmy2` 宿主机实测通过，保持 `lightrag/` 上游 0 侵入及 `ai-agent-platform` 0 代码改动。
