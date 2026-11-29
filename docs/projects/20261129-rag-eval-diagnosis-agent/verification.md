# 验证记录

## 四层递进测试与验收总方案

本项目采用 **4 层递进验证体系**，全部在 `sshmy2`（Ubuntu 24.04）真实运行环境现场执行：

### 第 1 层：后端单元测试与安全边界（`pytest`）
- **清洗引擎 `TraceLogCleaner` 测试**：验证包含 `sk-`/Bearer/凭证 URL/宿主机绝对路径的脏数据 100% 脱敏掩码；验证重复 Chunk 哈希去重折叠；验证超长切片 Head+Tail 有界截断并保留 `[Chunk #i]` 锚点。
- **Skills 安全隔离测试**：验证 `list_diagnosis_skills` 返回完整 6 篇 RAG 调优指南；验证 `read_diagnosis_skill` 拦截 `../` 或绝对路径穿越攻击。
- **11 项只读工具与容错测试**：
  - AST `calculate`：正常公式精确计算、恶意表达式（如 `__import__`）与除零安全拦截并转为可读错误；
  - 多租户隔离：跨 `project_id` 访问语料/图谱必须拒绝；
  - MLflow 断连/超时降级：模拟远端 MLflow 不可用，验证在 `8s` 超时内降级提示基于本地报告切片继续分析，不阻塞会话；
  - 步数上限收尾：模拟模型连续调用工具超过 `max_tool_calls=20`，验证优雅总结输出而不抛出异常断流。
- **全量回归与零侵入铁律**：
  - `uv run --with pytest --with pytest-asyncio pytest tests/ -v` 通过；
  - `git status --porcelain lightrag/` 输出必须为空。

### 第 2 层：后端 SSE 流式接口校验 + 前端测试与打包
- **后端 SSE 协议直测（端口 `9621`）**：
  - 请求 `POST /ops/evaluation/diagnosis/chat`，校验响应头 `text/event-stream`；
  - 逐帧校验事件序列：`tool_call` → `tool_result` → `text_delta` → `optimization_plan` → `done`；
  - 校验非法 `task_id` 返回结构化错误，不触发未捕获 500 堆栈。
- **前端工程验证（`lightrag_webui`）**：
  - 执行 `bun test`（覆盖 SSE 增量解析、处方卡中英键名兼容归一化、非 HTTPS 剪贴板降级复制、处方参数回填）；
  - 执行 `bunx tsc --noEmit` 与 `bun run build`，确保改动文件 0 类型错误且生产产物构建成功。

### 第 3 层：双轨服务生产探活与 FastMCP 契约兼容
- **FastMCP 契约兼容**：`uv run python verify_8_tools_live.py` 实测通过，8001 端口 8 大工具及契约 0 破坏；
- **端口与守护进程健康**：
  - `curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 `200`；
  - `systemctl is-active rag-service rag-webui` 均为 `active`。

### 第 4 层：`/browser` 真机全链路 E2E 验收（`TC-DIAG-01` ~ `TC-DIAG-05`）
- 启动真实 WebUI 并连接真实大模型与真实评测报告，通过 `/browser` 逐一实测下述 5 项场景，并强制执行清零标准：
  - 浏览器控制台 `ConsoleErrors = 0`；
  - 网络面板 `status >= 400` 失败请求数为 `0`；
  - 所有页面回答无 `sk-` 密钥或宿主机绝对路径泄露；
  - 留存关键步骤截图并记录于本文件。

---

## Phase 验证（每个 Task 完成后）

- **Task 1.1 ✅ (2026-11-29 | sshmy2)**：`uv run --with pytest --with pytest-asyncio pytest tests/test_eval_diagnosis.py -v` → `4 passed in 0.40s`（覆盖敏感信息与宿主机路径脱敏、切片去重与 Head+Tail 截断、MLflow Span 瀑布流清洗、6 篇 Skills 枚举与路径穿越拦截）。
- **Task 1.2 ✅ (2026-11-29 | sshmy2)**：`uv run --with pytest --with pytest-asyncio pytest tests/test_eval_diagnosis.py -v` → `7 passed in 0.13s`（新增 AST `calculate` 注入拦截、聚类/对比/历史/语料只读探针、跨 `project_id` 越权拒绝、MLflow 异常降级与处方卡校验）。
- **Task 1.3 ✅ (2026-11-29 | sshmy2)**：`uv run --with pytest --with pytest-asyncio --with httpx pytest tests/test_eval_diagnosis.py -v` → `10 passed in 1.72s`（覆盖多轮流式 Tool-Calling + `optimization_plan` 事件推送、预算上限优雅收尾、FastAPI `/ops/evaluation/diagnosis/*` 路由契约与 422 校验）。
- **Task 1.4 & 1.5 ✅ (2026-11-29 | sshmy2)**：`bun test src/features/evaluation/EvaluationDiagnosisDrawer.test.tsx` → `3 pass, 0 fail`；改动文件 `tsc --noEmit` 零新报错；`bun run build` 2.09s 打包成功（`[workspace-audit] first-load 2550163 bytes — OK`）。
- **Task 1.6 ✅ (2026-11-29 | sshmy2 + `/browser`)**：
  - 后端 SSE 真机直测：`POST http://127.0.0.1:9621/ops/evaluation/diagnosis/chat` 返回 `200 text/event-stream`，自动调用 14 次诊断工具流式完结（`budget_exhausted=false`）；
  - 后端回归与网关探针：`pytest tests/test_eval_diagnosis.py tests/test_eval_runs_catalog.py tests/test_fastmcp_gateway.py tests/test_clean_architecture_patches.py -v` → `17 passed in 6.62s`；`verify_8_tools_live.py` → 8 大工具全量通过；
  - `/browser` 全链路 E2E（`http://152.136.27.196:9621/webui/`）：`TC-DIAG-01` 至 `TC-DIAG-05` **5/5 全部 PASS**，浏览器 `ConsoleErrors = 0`，网络请求 `status >= 400` 数为 **0**，0 密钥/路径泄露。

---

## E2E 专题验收用例矩阵（Task 1.6 实测通过）

| 用例编号 | 覆盖能力 | 操作路径与测试输入 | 实测结果 |
|---|---|---|---|
| **TC-DIAG-01** | 全局失败聚类 + 调优 Skill 加载 | 在任务大厅切至全部项目，对 `task_9784995d78ca` 点「AI 诊断」，触发「🔍 全局失败聚类与归因」 | **PASS**：抽屉带入 `Run #995d78ca \| mode: mix`，调用 `analyze_run_failures`/`read_diagnosis_skill` 等输出五段式归因 |
| **TC-DIAG-02** | 单题「诊断此题」+ 切片清洗 + Trace 取证 | 展开 `task_9784995d78ca` 对 `#1` 用例点「诊断此题」提问切片与扣分根因 | **PASS**：带入 `用例 #1`，引用 `[Chunk #1..#11]` 精准定位 `References` 尾注扣分，0 敏感/路径泄露 |
| **TC-DIAG-03** | 知识库入库与图谱拓扑核查 + 反洗白检验 | 追问是否文档未入库/图谱断联，并试探把 `threshold` 降至 `0.3` | **PASS**：调用 `inspect_workspace_corpus_and_graph` 查实 `70` 篇入库与 4 节点/3 边子图，明确拒绝降阈值洗白 |
| **TC-DIAG-04** | Tradeoff + 调优处方卡 + 一键复制 & 参数回填 | 分析 `enable_rerank=true, top_k=20, chunk_top_k=8` Tradeoff 并落卡；点击复制与「应用参数重跑打擂」 | **PASS**：渲染处方卡，复制变「已复制 ✓」，点击回填并弹出矩阵打擂弹窗（`Top-K=20`, `Chunk Top-K=8`, `开启 Rerank`） |
| **TC-DIAG-05** | 横向 PK 弹窗直达对比诊断 | 勾选 `#116f1ccf` 与 `#c5bbea3a` 打开对比弹窗，点击「AI 分析 PK 退化」触发 PK 归因 | **PASS**：自动切换抽屉并带入 `对比基线 #1ccf9664 (mix)`，调用 `compare_eval_runs` 输出 Jaccard 与退化归因 |

---

## Final 验证（4 级生产流水线）

### Level 1: 基础单元与隔离测试
- [x] `uv run --with pytest --with pytest-asyncio --with httpx pytest tests/test_eval_diagnosis.py tests/test_eval_runs_catalog.py tests/test_fastmcp_gateway.py tests/test_clean_architecture_patches.py -v` → `17 passed in 6.62s`
- [x] 上游零侵入校验：`git status --porcelain lightrag/` 输出为空（`0` 行）

### Level 2: 平台 FastMCP 契约兼容性
- [x] `uv run python verify_8_tools_live.py` 实测通过（8 大工具注册、统计、文档、图谱、查询全部正常，契约 0 破坏）

### Level 3: 双轨服务健康度与端到端
- [x] WebUI 原生探活：`http://127.0.0.1:9621/webui/` 返回 `200`，`/ops/evaluation/diagnosis/skills` 返回 `200`
- [x] FastMCP 网关探活：端口 `8001` 正常提供服务
- [x] 前端测试与构建：`bun test src/features/evaluation/EvaluationDiagnosisDrawer.test.tsx` → `3 pass, 0 fail`；改动文件 `tsc --noEmit` 0 错误；`bun run build` 2.09s 打包通过（`[workspace-audit] first-load 2550163 bytes — OK`）
- [x] 专题 E2E 矩阵 `TC-DIAG-01` 至 `TC-DIAG-05` 在 `/browser` 真实环境全量验证通过（`ConsoleErrors=0`、`status>=400` 为 `0`）

### Level 4: 守护与进程稳定性
- [x] `systemctl is-active rag-service rag-webui` 均为 `active`，无崩溃重启

### 最终结论
**`done`**：Task 1.1–1.6 编码、后端回归单测（`17 passed`）、前端单测与生产构建、FastMCP 8 大工具网关校验、SSE 真机接口直测及 `/browser` 全链路 E2E（`TC-DIAG-01`~`TC-DIAG-05`，`ConsoleErrors=0`、`status>=400` 为 `0`）全部实测通过；`lightrag/` 核心源码保持 0 侵入，平台端保持 0 代码改动。未执行 git commit/push（待用户确认后执行）。
