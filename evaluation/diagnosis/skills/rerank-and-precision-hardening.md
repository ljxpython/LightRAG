# Rerank 重排与 Contextual Precision 精确度加固指南

触发场景：`contextual_precision` 低于阈值、`faithfulness` 正常但无关切片霸占前排时必读。

## 典型病灶特征
- 裁判 `reasons.contextual_precision` 明确指出：“前 N 个节点与问题无关，真正相关的证据出现在第 3、5、7 位”。
- `contexts_count` 过多（如 >15 条）导致无关文档混入前排，既拉低 `contextual_precision` 又诱发大模型注意力分散（Lost-in-the-Middle）。

## 标准化处方
1. **开启重排器（`enable_rerank: true`）**：利用精排模型（如 Bailian GTE Rerank）将真正回答问题的切片拉升至 Rank 1~3。
2. **收紧 `chunk_top_k` 与 `top_k`**：在开启 Rerank 后，把直接送入生成窗口的 `chunk_top_k` 收敛到 `6~10`，砍掉尾部弱相关切片。
3. **跨文档去噪核查**：若排在前列的噪声切片来自同名或历史废弃文档，建议配合 `ingestion-and-graph-topology-audit` 清理冗余或废弃版本文档。
