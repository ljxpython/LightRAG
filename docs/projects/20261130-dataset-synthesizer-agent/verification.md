# 验证记录

## Phase 验证（每个 Task 完成后）

- **Task 1.1 ~ 1.5 (sshmy2 现场实测)：**
  - `uv run --with pytest --with pytest-asyncio --with httpx pytest tests/test_dataset_generator.py tests/test_eval_diagnosis.py -v` -> **19 passed in 2.17s**
  - 真实语料端到端实测 (`--from-project 11111111-1111-4111-8111-111111111111 --size 4 --no-mlflow`):
    - 成功加载图谱桥接索引（实体 277 个，关系边 471 条）
    - Critic 质检现场成功拦截 1 道无依据脑补的 `conditional` 题目并自动重出补位
    - 进度条严格单调递增：`15% -> 25% -> 43% -> 57% -> 71% -> 85% -> 90% -> 100%`，输出 `[TOTAL_CASES: 4]`

## Final 验证（4 级生产流水线）

### Level 1: 基础单元与隔离测试
- [x] `pytest tests/test_dataset_generator.py tests/test_eval_diagnosis.py -v` 全部通过（19/19 passed）
- [x] `git status --porcelain lightrag/` 输出为空（0 侵入）

### Level 2: 平台 FastMCP 契约兼容性
- [x] 端口 `8001` 正常监听，未改动任何 FastMCP tool 签名或平台数据契约

### Level 3: 双轨服务健康度与端到端
- [x] WebUI 原生探活：`curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 `HTTP/1.1 200 OK`
- [x] `sshmy2` 真实物理项目合成实测通过

### Level 4: 守护与进程稳定性
- [x] `systemctl is-active rag-service rag-webui` 均为 `active`

### 最终结论
`done` — 所有 P0/P1 改造均已在 `sshmy2` 现场落地、通过自动化单测与真实语料端到端实测，服务运行正常。
