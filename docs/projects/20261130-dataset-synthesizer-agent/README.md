# 专属题库合成 Agent 架构升级（Graph-Guided Synthesizer Agent）

- **时间：** 2026-11-30
- **目标：** 将 `evaluation/dataset_generator.py` 从“随机盲抽 + 单发 Prompt 脚本”升级为“图谱感知 + 分层覆盖规划 + Critic 质检闭环”的工业级出题 Agent，并修复增量演化与网关调度中的核心 Bug。
- **影响模块：** `evaluation/dataset_generator.py`, `run_lightrag_webui_server.py`, `tests/test_dataset_generator.py`
- **状态：** 已完成（已于 `sshmy2` 实测验收通过，待用户确认提交）

## 核心承诺
- **平台端改动：** 0 行代码修改（完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 保持官方纯净，可随时升级）

## 方案概述

1. **P0 止血修复**：
   - 修复 `MODIFY` 增量重校无脑取 `mod_chunks[0]` 的 Bug，改为按 `source_chunk_ids` 精确命中 + 词面相似度召回 Top-2 相关切片；
   - Checkpoint 绑定 `(project_id, snapshot_hash)` 血缘指纹，彻底防止跨项目断点污染；
   - 修复 `max_tokens=1024` 截断、JSON 尾逗号/围栏解析容错及进度条百分比倒退问题；
   - 修复网关 `catalog_mgr` 在增量模式下 `cases_count` 记录失真问题；移除或显式标记名不副实的 `deepeval`/`ragas` 空壳分支。

2. **P1 升级为真·出题 Agent（三段式闭环）**：
   - **CorpusPlanner（语料与图谱规划器）**：读取物理目录的 `kv_store_entity_chunks.json` 与 `kv_store_relation_chunks.json`，构建共享实体桥接（Entity-Bridge）与关系边桥接（Relation-Bridge）的真实跨文档多跳切片对；单切片题采用文档/切片分层轮询与无放回覆盖策略，确保核心文档均匀覆盖。
   - **Generator（多策略出题器）**：在多跳 Prompt 中注入真实桥梁实体/关系上下文，提升出题准确度与推理深度。
   - **CriticGate（质检与去重门禁）**：对候选 QA 对进行轻量化自检（忠实度/可推导性、独立无悬空指代、多跳必要性）以及 n-gram/Jaccard 题目查重，不达标则打回重出或丢弃补位。
