# RAG 四步漏斗取证法与链路分析指南

触发场景：每次开始诊断单场 Run、单题失败或耗时飙升前必读。

## 四步取证漏斗（严禁跳步盲猜）
1. **全局聚类定盘（`analyze_run_failures` / `read_run_overview`）**：
   - 先统计未通过用例在 `faithfulness`、`answer_relevancy`、`contextual_recall`、`contextual_precision`、`counterfactual` 上的失分分布；
   - 计算平均 RAG 耗时与裁判耗时占比，识别是“个别长尾题”还是“系统性参数失配”。
2. **版本/模式对照（`compare_eval_runs` / `list_dataset_run_history`）**：
   - 若用户做多模式打擂（如 `mix` vs `hybrid`）或历史回归对比，优先看 `regressed` 退化题和 `jaccard_similarity`（切片重合度）。
3. **单题证据与切片锚点剖析（`inspect_case_evidence`）**：
   - 对比 `question`、`ground_truth`、`answer` 与 DeepEval `reasons`；
   - 核对清洗后的 `[Chunk #i | doc]` 切片排序：关键证据到底“根本没召回”，还是“排在第 5~10 位被噪声压死”？
4. **Trace 与图谱底层核查（`fetch_cleaned_mlflow_trace` + `inspect_workspace_corpus_and_graph`）**：
   - 查看 `eval_case_#XX` 下 `lightrag_retrieval`、`rag_generation`、`deepeval_judgement` 三个 Span 的耗时与异常；
   - 确认对应知识库项目是否真的完成了入库且存在相关实体/边。
