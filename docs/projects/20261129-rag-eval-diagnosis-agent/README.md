# LightRAG AI 评测诊断与调优专家 (RAG Eval Diagnosis Agent)

- **时间：** 2026-11-29
- **目标：** 基于 `ai-agent-platform` 专题 11（AI 诊断分析师）的核心工程思路，为 LightRAG 评测工坊外挂构建一个轻量级、只读取证、懂检索拓扑与图谱机理的 **AI 评测诊断与调优专家 Agent**，实现“失败自动聚类 → Trace/切片清洗溯源 → 四层归因 → 可执行参数/Prompt 调优处方 → 多轮探讨 → 复测闭环”。
- **影响模块：**
  - `evaluation/diagnosis/`（新增外挂模块包：诊断 Agent 循环、确定性清洗器 `TraceLogCleaner`、只读分析工具集、6 篇调优 `skills/*.md`）
  - `run_lightrag_webui_server.py`（新增 `/ops/evaluation/diagnosis/chat` SSE 流式诊断接口与诊断上下文聚合辅助）
  - `lightrag_webui/src/features/evaluation/`（新增 `EvaluationDiagnosisDrawer.tsx` 诊断抽屉与行动建议卡；在 `EvaluationTaskCenter.tsx` 与 `EvaluationComparisonModal.tsx` 注入多入口上下文穿透按钮）
  - `tests/test_eval_diagnosis.py`（新增诊断清洗器、工具安全边界与接口契约单测）
- **状态：** 已完成（done）

---

## 核心承诺
- **平台端改动：** 0 行代码修改（`ai-agent-platform` 的 `platform-api` 与 `runtime-service` 不动一行，完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 官方核心库保持 100% 纯净，所有诊断能力全部收敛在 `evaluation/diagnosis/` 与外挂 WebUI 服务层）
- **KISS 零重依赖原则：** 复用 LightRAG 现有 `openai>=2.0.0` AsyncOpenAI 客户端、SQLite `catalog_manager.py`、本地 JSON 评测报告及现有 `mlflow` 客户端，**不引入** LangGraph、PostgreSQL、Loki 等重型异构基础设施。

---

## 一、 跨项目思路借鉴与差异化适配

借鉴 `/Users/lijiaxin/PyCharmMiscProject/ai-agent-platform/docs/projects/20261128-independent-eval-platform/11-eval-diagnosis-skills-and-trace-analysis.md` 经实战验证的 6 大核心设计，并针对 LightRAG「图谱+向量混合 RAG 底座」特性做精准适配：

| 维度 | `ai-agent-platform` 专题 11 思路 | LightRAG 评测诊断专家适配设计 |
|---|---|---|
| **1. 知识组织** | `skills/*.md` 渐进披露按需加载，不撑爆 System Prompt | 建设 6 篇 RAG 专属调优 Skill（检索拓扑、`top_k`/Rerank 调优、切片与图谱诊断、Prompt/拒答/反事实加固、时延与 Token 预算、DeepEval 裁判核验） |
| **2. 证据清洗** | `TraceLogCleaner` 确定性清洗（脱敏、去噪、折叠、Head+Tail 截断、瀑布流计算） | 针对 LightRAG 报告中动辄数十 KB 的 `contexts` 切片与 MLflow Span 做确定性清洗：API Key/本地路径脱敏、重复 Chunk 去重、超长切片 Head+Tail 截断并保留 `chunk_idx`/`span_id` 锚点 |
| **3. 取证漏斗** | 先全局聚类（`analyze_run_failures`）后单题深挖 + AST `calculate` 防心算错误 | 新增 `analyze_run_failures` 按 5 大指标×模式×耗时分布聚类；复用既有 `compare_evaluation_runs` 做 PK 归因；挂载 AST 安全计算器精确核算分数 $\Delta$、耗时占比与召回重叠度 |
| **4. 归因红线** | 严格区分 `infra_error` / `eval_artifact_issue` / `data_gap` / `retrieval_gap` / `reasoning_gap`，绝不洗白分数 | 确立 LightRAG 四层归因模型：基础设施/裁判异常、考题/Ground Truth 瑕疵、入库切片与图谱缺陷（查 `catalog_manager` + `graph_explorer`）、检索重排与生成调优缺陷 |
| **5. 交互沉淀** | 5 段式工程顾问框架 + `emit_optimization_plan` 结构化行动建议卡 | 输出“证据锚点 → 链路还原 → 参数/Prompt Diff 处方 → Tradeoff 风险 → 复测建议”，生成 **LightRAG 专属调优参数卡**，支持一键复制或直接带入「重新打擂」表单复测 |
| **6. 多入口穿透** | 单场 Run、单题卡片、横向 PK 弹窗一键带上下文呼出抽屉 | 在 `EvaluationTaskCenter.tsx`（单场/单题 `TestCaseCard`）与 `EvaluationComparisonModal.tsx`（PK 对比弹窗）统一接入「AI 诊断」入口，透传 `task_id`、`mode`、`test_number`、`baseline` 上下文 |

---

## 二、 总体架构设计

```mermaid
flowchart LR
    User["研发 / 评测人员\n(任务大厅 / 单题卡片 / PK 对比弹窗)"] --> Drawer["EvaluationDiagnosisDrawer.tsx\n(SSE 流式对话 + 上下文胶囊 + 调优处方卡)"]
    Drawer -->|"POST /ops/evaluation/diagnosis/chat (SSE)"| Server["run_lightrag_webui_server.py"]
    Server --> Agent["evaluation/diagnosis/agent.py\n(轻量 AsyncOpenAI Tool-Calling 循环\nmax_steps=16 · handle_tool_error)"]

    Agent -->|1. 按需加载调优指南| Skills["list_diagnosis_skills / read_diagnosis_skill\n(evaluation/diagnosis/skills/*.md)"]
    Agent -->|2. 报告聚类与对比| ReportTools["read_run_overview / analyze_run_failures\ninspect_case_evidence / compare_eval_runs\nlist_dataset_run_history"]
    Agent -->|3. 链路与知识库只读探针| DeepTools["fetch_cleaned_mlflow_trace\ninspect_workspace_corpus_and_graph"]
    Agent -->|4. 精确计算与收敛卡片| LocalTools["calculate\nemit_optimization_plan"]

    ReportTools & DeepTools --> Cleaner["TraceLogCleaner 确定性清洗引擎\n脱敏 · 切片去重 · Head+Tail 截断 · 耗时拆解"]
    Cleaner --> SQLite[("catalog.sqlite\neval_runs / projects / datasets")]
    Cleaner --> Reports[("evaluation/results/*.json\n题集明细 / contexts / reasons")]
    Cleaner --> MLflow["EvalFlow (MLflow)\nlightrag_retrieval / rag_generation / deepeval_judgement"]
    Cleaner --> Graph["workspace_manager & graph_explorer\n(只读文档清单与局部 N 度实体拓扑)"]
```

---

## 三、 核心模块与功能清单

### 3.1 轻量级诊断 Agent 引擎（`evaluation/diagnosis/agent.py`）
- **模型复用**：直接复用环境变量 `EVAL_LLM_MODEL` / `LLM_MODEL`、`LLM_BINDING_HOST`、`LLM_BINDING_API_KEY`，零额外配置。
- **可控预算与容错**：参考专题 11 经验教训，设置单轮最大工具调用步数上限（如 `max_tool_calls=20`）并在超限时优雅总结输出而非崩溃；所有工具异常捕获并回传结构化错误文本给模型自纠。
- **流式 SSE 输出**：通过 FastAPI `StreamingResponse` 向前端推送 `thought_tool_call`（正在调用哪个工具）、`text_delta`（流式正文）、`optimization_plan`（结构化行动建议卡 JSON）与 `done` 事件。

### 3.2 确定性数据清洗管道（`evaluation/diagnosis/cleaner.py`）
1. **敏感信息脱敏（Redaction）**：正则掩码 `sk-`、`Bearer `、`api_key`、`password`、内网凭证 URL 及宿主机绝对路径前缀。
2. **检索切片压缩与编号锚定**：单题 `contexts` 往往有 8~40 个 Chunk；清洗器计算文本哈希去重，对每个切片保留 `[Chunk #i | doc_name]` 锚点，超过单段上限（默认 `1200` 字符）做 **Head+Tail 有界截断**并标注原始长度，支持按 `chunk_index` 精读全文。
3. **MLflow Span 树清洗**：通过 `mlflow.MlflowClient().get_trace(trace_id)`（带 `8s` 超时与降级兜底）拉取 `eval_case_#XX` 下的 `lightrag_retrieval`、`rag_generation`、`deepeval_judgement` 三个 Span，计算 RAG 耗时占比、裁判耗时占比及异常栈摘录。

### 3.3 诊断工具矩阵（10 项严格只读/分析工具）

| 工具名称 | 数据源 | 核心职责 |
|---|---|---|
| `list_diagnosis_skills` / `read_diagnosis_skill` | `evaluation/diagnosis/skills/*.md` | 列举并按需读取 6 篇 RAG 调优方法论（含路径穿越防护） |
| `read_run_overview` | `catalog.sqlite` + `results/*.json` | 读取场次元数据（`modes`、`top_k`、`overall_score`、`pass_rate`、分阶段耗时） |
| `analyze_run_failures` | `results/*.json` | 扫描全量 Case，按“未达标指标 × 检索模式 × 耗时分位 × 常见扣分关键词”输出聚类摘要 |
| `inspect_case_evidence` | `results/*.json` | 清洗并返回单题 `question`、`ground_truth`、`answer`、`scores`、`reasons` 及截断锚定后的 `contexts`（支持 `chunk_index` 精读） |
| `fetch_cleaned_mlflow_trace` | EvalFlow (MLflow) | 根据 `trace_id` 拉取清洗后的 Span 瀑布流与中间属性；MLflow 不可用时自动降级提示 |
| `compare_eval_runs` | 复用 `compare_evaluation_runs` 逻辑 | 对比两组打擂（同场不同模式或跨场版本），输出 5 维指标 $\Delta$、`regressed` 退化题与切片 Jaccard 重合度 |
| `list_dataset_run_history` | `catalog.sqlite` | 查询同评测集 / 同项目历史打擂演进曲线，定位质量退化拐点 |
| `inspect_workspace_corpus_and_graph` | `catalog_manager` + `workspace_manager` + `graph_explorer` | **LightRAG 专属只读探针**：核对文档是否入库、活跃版本 `rev_N` 与实体 N 度邻接是否存在断联（严格限制深度与节点数，防内存爆炸） |
| `calculate` | Python AST 安全求值 | 精确计算指标 $\Delta$、百分比变化、耗时占比，严禁 LLM 心算 |
| `emit_optimization_plan` | 本地结构化载荷 | 输出含 `root_cause_layer`、`recommended_params`（如 `mode/top_k/chunk_top_k/enable_rerank/max_total_tokens`）、`prompt_diff`、`tradeoffs`、`verification_steps` 的行动卡 |

### 3.4 6 篇 RAG 诊断与调优 Skills（`evaluation/diagnosis/skills/`）
1. `rag-trace-and-funnel-analysis.md`：四步漏斗取证法（全局聚类 → 对比定位 → 单题切片与裁判理由核对 → MLflow Trace/图谱探针）。
2. `four-layer-rca-and-anti-cheat.md`：四层归因判据与“反洗白分数”红线（严格区分考题瑕疵 vs 真实系统缺陷）。
3. `retrieval-mode-and-topk-tuning.md`：`naive` / `local` / `global` / `hybrid` / `mix` 适用场景、`top_k` 与 `chunk_top_k` 配比、Contextual Recall vs Precision 权衡矩阵。
4. `rerank-and-precision-hardening.md`：Rerank 开关策略、无关切片抢占前排（Precision 暴跌）的排查与 `max_total_tokens` 预算控制。
5. `ingestion-and-graph-topology-audit.md`：切片碎裂、表格/跨页丢失、`unknown_source` 与图谱实体孤岛排查方法。
6. `prompt-refusal-and-counterfactual-tuning.md`：`user_prompt` 约束注入、华为 RGB 拒答（Negative Rejection）与反事实鲁棒性（Counterfactual）话术加固。

### 3.5 前端交互与闭环复测（`lightrag_webui`）
- **3 个上下文穿透入口**：
  1. 任务大厅单场 Run 展开头部：「🩺 AI 诊断本场」按钮（透传 `task_id` + 当前 `mode`）；
  2. 单题 `TestCaseCard` 右上角（紧邻 `🔗 链路 (Trace)`）：「🔬 诊断此题」按钮（透传 `task_id` + `mode` + `test_number`）；
  3. `EvaluationComparisonModal.tsx` 右上角：「🩺 AI 分析 PK 退化」按钮（透传 `baseline` 与 `comparison` 对比目标）。
- **右侧滑出式专家抽屉（`EvaluationDiagnosisDrawer.tsx`）**：
  - 顶部显示当前上下文胶囊（Run ID / 模式 / 题号 / 对比基线）；
  - 提供 4 个开箱即用快捷指令（全局失败聚类归因、单题切片与扣分剖析、检索模式与 Rerank 调优建议、PK 退化对比）；
  - 渲染 `emit_optimization_plan` 输出的结构化「LightRAG 调优处方卡」，支持 **一键复制改造清单** 与 **一键填入重跑打擂参数**（如自动回填推荐的 `mode`、`top_k`、`enable_rerank`、`user_prompt` 到新建打擂表单，真正跑通诊断→优化→复测闭环）。

---

## 四、 接口变更、多租户隔离与并发读租约说明

- **接口变更**：仅在 `run_lightrag_webui_server.py` 的 `ops_router` 下新增 `/evaluation/diagnosis/chat`（POST，SSE）与 `/evaluation/diagnosis/skills`（GET，可选列举）；**不改动**端口 8001 FastMCP 8 大核心工具签名，**不改动** `_ResultV2` 契约。
- **多租户隔离与安全**：`inspect_workspace_corpus_and_graph` 等工具严格限定在当前 `task_id` 关联的 `project_id` 物理工作区内执行只读查询，严禁跨租户/跨项目越权访问；工具输入做路径白名单校验（禁止 `..` 路径穿越）。
- **并发读租约处理**：当诊断工具读取图谱或文档清单时，严格通过 `workspace_manager` / `lease_manager` 的只读租约路径或只读文件快照读取，不阻塞正常线上 CAS 版本切换（`active -> revisions/rev_N`），也不在有在读查询时强制释放存储句柄。
