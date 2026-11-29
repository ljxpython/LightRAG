# 任务列表

## 进度追踪

| Task | 状态 | 负责环境 |
|---|---|---|
| Task 1.1: 构建确定性清洗引擎 `TraceLogCleaner` 与 6 篇 RAG 调优 Skills | [x] 已完成 | sshmy2 |
| Task 1.2: 实现 11 项只读诊断工具与 RAG/图谱/MLflow 只读取证适配 | [x] 已完成 | sshmy2 |
| Task 1.3: 开发轻量级诊断 Agent 引擎与 WebUI 后端 SSE 流式接口 | [x] 已完成 | sshmy2 |
| Task 1.4: 开发前端 `EvaluationDiagnosisDrawer` 抽屉与调优处方卡 | [x] 已完成 | sshmy2 |
| Task 1.5: 打通三入口上下文穿透与“处方参数回填重跑”闭环 | [x] 已完成 | sshmy2 |
| Task 1.6: 端到端全链路实测验收（含单测、真实大模型问答与 UI 闭环） | [x] 已完成 | sshmy2 |

---

## 任务详情

### Task 1.1: 构建确定性清洗引擎 `TraceLogCleaner` 与 6 篇 RAG 调优 Skills
- **改动内容：**
  1. 新增 `evaluation/diagnosis/cleaner.py`，实现敏感信息正则脱敏（`sk-`/Bearer/API Key/绝对路径）、切片列表哈希去重、保留 `[Chunk #i | doc]` 锚点的 Head+Tail 有界截断，以及 MLflow Span 树耗时占比与异常摘要清洗；
  2. 新增 `evaluation/diagnosis/skills/` 目录及 6 篇 Markdown 调优知识文档（漏斗取证、四层归因与反洗白、检索模式与 `top_k`、Rerank 与精确度、入库与图谱拓扑、Prompt 拒答与反事实加固），并实现带路径穿越防护的 `list_diagnosis_skills` / `read_diagnosis_skill`。
- **代码位置：** `evaluation/diagnosis/cleaner.py`、`evaluation/diagnosis/skills/*.md`
- **预期结果：** 长达数万字符的 `contexts` 与原始 Span JSON 可确定性压缩至可控上下文预算且零敏感信息泄露；6 篇 Skill 支持按需安全读取。
- **验证项：** `uv run --with pytest pytest tests/test_eval_diagnosis.py -k "cleaner or skills" -v`

---

### Task 1.2: 实现 10 项只读诊断工具与 RAG/图谱/MLflow 只读取证适配
- **改动内容：**
  1. 在 `evaluation/diagnosis/tools.py` 中实现 `read_run_overview`、`analyze_run_failures`（全局聚类）、`inspect_case_evidence`（支持按 `chunk_index` 精读）、`fetch_cleaned_mlflow_trace`（调用 `mlflow.MlflowClient().get_trace` 带 `8s` 超时与降级）、`compare_eval_runs`（复用现有比对与 Jaccard 计算逻辑）、`list_dataset_run_history`（查 `catalog.sqlite`）、`inspect_workspace_corpus_and_graph`（只读核查文档与局部 N 度图谱，遵循读租约与深度限制）、`calculate`（AST 安全求值）与 `emit_optimization_plan`（输出结构化处方载荷）；
  2. 所有工具统一强制只读、校验 `project_id` 边界，并捕获异常转为可读自纠文本。
- **代码位置：** `evaluation/diagnosis/tools.py`、`evaluation/diagnosis/schemas.py`
- **预期结果：** 工具集可在无远端 MLflow（自动降级）和真实本地/远端数据下稳定执行，无任何写库或修改核心源码行为。
- **验证项：** `uv run --with pytest pytest tests/test_eval_diagnosis.py -k "tools or calculate or isolation" -v`

---

### Task 1.3: 开发轻量级诊断 Agent 引擎与 WebUI 后端 SSE 流式接口
- **改动内容：**
  1. 新增 `evaluation/diagnosis/agent.py`，基于 `openai.AsyncOpenAI` 实现多轮 Tool-Calling 诊断主循环（集成 5 段式工程顾问 System Prompt、`max_tool_calls=20` 步数上限及超限优雅收尾机制）；
  2. 在 `run_lightrag_webui_server.py` 的 `ops_router` 新增 `POST /evaluation/diagnosis/chat` SSE 流式端点，推送 `tool_call`、`tool_result`、`text_delta`、`optimization_plan` 与 `done` 事件。
- **代码位置：** `evaluation/diagnosis/agent.py`、`run_lightrag_webui_server.py` → `diagnosis_chat_stream`
- **预期结果：** 后端能稳定流式输出诊断推理、实时工具进度与结构化调优行动卡，且不影响现有 8001/9621 核心服务稳定性。
- **验证项：** `uv run --with pytest pytest tests/test_eval_diagnosis.py -k "agent or api" -v`

---

### Task 1.4: 开发前端 `EvaluationDiagnosisDrawer` 抽屉与调优处方卡
- **改动内容：**
  1. 在 `lightrag_webui/src/api/` 补充诊断 SSE 流式消费客户端；
  2. 新增 `lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.tsx`，实现多轮流式对话气泡、工具调用折叠进度条、上下文标签胶囊、4 个场景化快捷指令按钮，以及结构化「LightRAG 调优处方卡」（展示根因层、推荐超参矩阵、`user_prompt` Diff、Tradeoff 评估、验证步骤与一键复制按钮）。
- **代码位置：** `lightrag_webui/src/features/evaluation/EvaluationDiagnosisDrawer.tsx`、`lightrag_webui/src/api/`
- **预期结果：** 抽屉组件交互流畅，支持非 HTTPS 剪贴板降级复制，TypeScript 编译与前端单测 0 报错。
- **验证项：** `cd lightrag_webui && bun test && bun run lint && bun run build`

---

### Task 1.5: 打通三入口上下文穿透与“处方参数回填重跑”闭环
- **改动内容：**
  1. 在 `EvaluationTaskCenter.tsx` 的单场 Run 展开面板增加「🩺 AI 诊断本场」，在 `TestCaseCard` 增加「🔬 诊断此题」；
  2. 在 `EvaluationComparisonModal.tsx` 增加「🩺 AI 分析 PK 退化」入口，点击后携带 `baseline` 与 `comparison` 目标呼出诊断抽屉；
  3. 实现诊断处方卡的「应用参数重跑打擂」按钮，一键将建议的 `mode`、`top_k`、`chunk_top_k`、`enable_rerank`、`user_prompt` 回填至新建评测任务表单。
- **代码位置：** `lightrag_webui/src/features/evaluation/EvaluationTaskCenter.tsx`、`lightrag_webui/src/features/evaluation/EvaluationComparisonModal.tsx`
- **预期结果：** 三个入口均能精准带入上下文开启专家会话，且优化处方能闭环流转到下一轮打擂复测。
- **验证项：** `cd lightrag_webui && bunx tsc --noEmit && bun test && bun run build`

---

### Task 1.6: 端到端全链路实测验收（含单测、真实大模型问答与 UI 闭环）
- **改动内容：**
  1. 在 `sshmy2` 宿主机部署新前端构建产物并重启 WebUI/服务进程；
  2. 使用真实评测报告（含多模式、失败用例、MLflow Trace）执行 `TC-DIAG-01` 至 `TC-DIAG-05` 全链路验收，检查 `lightrag/` 核心源码零侵入（`git status --porcelain lightrag/` 为空）。
- **代码位置：** 全专项验证（无业务代码改动）
- **预期结果：** 全部自动化单测、4 级生产流水线及 5 项 E2E 场景全部实测通过，留存验收记录于 `verification.md`。
- **验证项：** 见 `verification.md` 全量检查清单
- **状态：** `[x]` 已完成
