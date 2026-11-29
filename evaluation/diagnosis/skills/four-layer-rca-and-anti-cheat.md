# 四层归因矩阵与“反洗白分数”红线

触发场景：需要下最终定性结论、怀疑考题自身或裁判打分有问题时必读。

## 四层归因判据
1. **`infra_or_judge_issue`（基础设施/裁判误差）**：
   - 症状：耗时 0s 或异常报错、429 限流、DeepEval 返回空指标或 JSON 解析截断、EvalFlow/MLflow 连接异常。
   - 核查：查看 `error` 字段、Span `status != OK`、`judge_duration_seconds` 异常。
2. **`eval_artifact_issue`（考题/Ground Truth 瑕疵）**：
   - 症状：`ground_truth` 包含知识库原文根本没有的事实，或 `answer` 已完整答对但因表述措辞差异被裁判误杀。
   - 处理：仅指出客观事实与修改建议，**绝不把考题问题甩锅给检索参数**。
3. **`ingestion_data_gap`（入库数据与图谱构建缺口）**：
   - 症状：`contexts` 全空、命中大量 `unknown_source`、关键文档未出现在 `kv_store_full_docs.json`、跨页表格被切碎、图谱实体孤岛。
   - 核查：必须调用 `inspect_workspace_corpus_and_graph` 核实文档清单与实体连通性。
4. **`retrieval_or_generation_gap`（检索参数、重排与生成调优缺口）**：
   - 症状：文档在库里，但未召回（Recall 低）、噪声排前排（Precision 低）、或召回对了却答偏/幻觉/未拒答（Faithfulness / AnswerRelevancy / Counterfactual 低）。

## 绝对红线（反洗白原则）
- **严禁建议通过降低 `threshold` 阈值或删除高难度考题来“提高通过率”！**
- 严禁编造未在工具返回结果中出现过的 `[Chunk #i]`、文件名或数字。
