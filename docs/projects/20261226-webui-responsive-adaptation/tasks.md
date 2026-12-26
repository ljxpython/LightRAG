# 任务列表

## 进度追踪

| Task | 阶段 | 状态 | 负责环境 |
| --- | --- | --- | --- |
| Task 0.1: 大屏与 Mac 改造前基线截图与缺陷清单 | Phase 0 | [x] 已完成 | 本地 `bsk` + `sshmy2:9621` |
| Task 1.1: `useViewport` Hook 与 `bun test` 边界单测 | Phase 1 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 1.2: Tailwind v4 容器宿主、流体令牌与 `index.html` 安全区 | Phase 1 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 1.3: `Dialog` 矮屏/安全区增强与轻量 `DesktopHintBanner` 原语 | Phase 1 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 2.1: 桌面/Mac 壳层（`App` / `AppSidebar` / `SiteHeader`）与 `TAB_TITLES` 漏键修复 | Phase 2 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 2.2: `DashboardOverview`、`ReleaseConsole` 与 `RetrievalView` / `/workspace` 适配 | Phase 2 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 2.3: `GraphStudio` 三栏容器感知与 `DocumentManager` 宽表格适配 | Phase 2 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 2.4: `EvaluationStudio` / `TaskCenter` / `ComparisonModal` Mac 视口适配 | Phase 2 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 2.5: Phase 2 大屏与 Mac 浅深双主题真实截图复检 | Phase 2 | [x] 已完成 | 本地 `bsk` + `sshmy2:9621` |
| Task 3.1: 手机端侧滑导航抽屉与 `SiteHeader` 精简 | Phase 3 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 3.2: P0（登录、`/workspace`、问答、概览）与 P1/P2 分层降级落地 | Phase 3 | [x] 已完成 | `sshmy2` / `lightrag_webui` |
| Task 3.3: Phase 3 手机端（`390×844` / `375×667`）截图复检与真机边界留档 | Phase 3 | [x] 已完成 | 本地 `bsk` + `sshmy2:9621` |
| Task 4.1: 全量构建、Workspace 首屏预算校验与文档收口（本轮不固化 Playwright） | Phase 4 | [x] 已完成 | `sshmy2` + 本地 |

> **规则**：状态仅在真实代码落地与真实执行日志/截图验证后更新，严禁“头部标 done、表格写待开始”。

## 任务详情

### Task 0.1: 大屏与 Mac 改造前基线截图与缺陷清单
- **改动内容：** 使用 `bsk 0.7.1` 对 `webui`（6 个 Tab）与 `/workspace` 在 `1920×1080`、`1440×900`、`1280×800`（重点补抓 `1280×800` 侧边栏展开态）采集 PNG 截图 + AABB 重叠/横向溢出/裁切/字体采样/console 报错 JSON；逐张看图形成缺陷清单（D-01~）。
- **代码位置：** 仅产出报告至 `docs/projects/20261226-webui-responsive-adaptation/verification.md`（临时 PNG 不入库，放入 `.gitignore` 忽略目录或对话 artifact 目录）。
- **预期结果：** 锁死当前全部真实 P0/P1/P2 视觉缺陷，不靠肉眼猜测动代码。
- **验证项：** 覆盖全部核心路由 × 3 档视口，并记录机器探测盲区（如父容器硬裁剪）。
- **状态：** `[x]` 已完成

### Task 1.1: `useViewport` Hook 与 `bun test` 边界单测
- **改动内容：** 新增零依赖 `src/hooks/useViewport.ts`（基于 `window.matchMedia` + `useSyncExternalStore`），输出 `tier`（`mobile | tablet | compact-desktop | desktop | wide`）、`isMobile`（`< 1024px`）、`isCompactDesktop`（`1024~1365px`）、`isWide`（`>= 1920px`）。
- **代码位置：** `lightrag_webui/src/hooks/useViewport.ts`、`lightrag_webui/src/hooks/useViewport.test.ts`
- **预期结果：** 全站统一视口感知入口，SSR/测试环境安全降级。
- **验证项：** `cd lightrag_webui && bun test src/hooks/useViewport.test.ts`
- **状态：** `[x]` 已完成

### Task 1.2: Tailwind v4 容器宿主、流体令牌与 `index.html` 安全区
- **改动内容：** 在 `index.html` 补齐 `viewport-fit=cover`；在 `src/index.css`（唯一生效样式入口）新增 `@utility` / 语义类：`.lr-content-container`（`@container`）、`.lr-safe-top` / `.lr-safe-bottom`、`.lr-responsive-grid`、`clamp()` 流体标题令牌与 `.lr-tabular`。**严禁**修改 `tailwind.config.js` 加 `@config`。
- **代码位置：** `lightrag_webui/index.html`、`lightrag_webui/src/index.css`
- **预期结果：** 不装任何新 npm 依赖即可使用原生 `@container` 与流体排版。
- **验证项：** `cd lightrag_webui && bun run build`（同步确认 `workspace-audit` 首屏字节在预算内）
- **状态：** `[x]` 已完成

### Task 1.3: `Dialog` 矮屏/安全区增强与轻量 `DesktopHintBanner` 原语
- **改动内容：** 为 `DialogContent` 增加 `max-h-[calc(100dvh-2rem)] overflow-y-auto` 与窄屏边距 `w-[calc(100%-1.5rem)]`，`DialogFooter` 允许 `flex-wrap gap-2`；新增轻量 `DesktopHintBanner.tsx`（仅 `< lg` 显示、可关闭，供 P2 复杂桌面页复用）。
- **代码位置：** `lightrag_webui/src/components/ui/Dialog.tsx`、`lightrag_webui/src/components/layout/DesktopHintBanner.tsx`
- **预期结果：** 弹窗在 `1280×800` 与 `375×667` 不超屏、底部按钮不遮挡；P2 提示组件可复用且零重依赖。
- **验证项：** `cd lightrag_webui && bun test` + `bun run build`
- **状态：** `[x]` 已完成

### Task 2.1: 桌面/Mac 壳层（`App` / `AppSidebar` / `SiteHeader`）与 `TAB_TITLES` 漏键修复
- **改动内容：** `App.tsx` 主布局从 `h-screen w-screen` 切至 `h-dvh w-full`；接入 `useViewport` 实现 `isCompactDesktop` 未显式设置偏好时默认折叠侧边栏（尊重手动切换偏好，不来回弹跳）；主内容容器挂载 `@container`；`SiteHeader.tsx` 移除左侧写死 `min-w-[200px]`、合理限制检索框与右侧控件在 `1280px` 下的收缩/断行，并补全 `TAB_TITLES.evaluation = '评测工坊'`。
- **代码位置：** `lightrag_webui/src/App.tsx`、`lightrag_webui/src/components/layout/AppSidebar.tsx`、`lightrag_webui/src/features/SiteHeader.tsx`
- **预期结果：** `1280×800` 默认多抢回 `~176px` 主内容宽度；顶栏在 `1280/1440/1920` 零重叠、面包屑标题准确。
- **验证项：** `cd lightrag_webui && bun test src/features/SiteHeader.test.tsx` + `bsk` 桌面三档复检
- **状态：** `[x]` 已完成

### Task 2.2: `DashboardOverview`、`ReleaseConsole` 与 `RetrievalView` / `/workspace` 适配
- **改动内容：** 按 Phase 0 缺陷清单整改：`DashboardOverview` 加大屏合理 `max-w` 收口、卡片网格与数字 `tabular-nums` 统一；`ReleaseConsole` 对齐流体页头与容器查询；`RetrievalView` 与 `WorkspaceApp` 验证 `1280×800` 矮屏下消息流高度、输入栏比例及代码块/表格不撑破气泡。
- **代码位置：** `lightrag_webui/src/features/dashboard/DashboardOverview.tsx`、`lightrag_webui/src/features/release/ReleaseConsole.tsx`、`lightrag_webui/src/features/RetrievalView.tsx`、`lightrag_webui/src/features/workspace/`
- **预期结果：** 三类核心页在 `1280/1440/1920` 均衡舒适，无孤儿卡片、无裁切。
- **验证项：** `cd lightrag_webui && bun test src/features/RetrievalView.test.tsx src/features/workspace/`
- **状态：** `[x]` 已完成

### Task 2.3: `GraphStudio` 三栏容器感知与 `DocumentManager` 宽表格适配
- **改动内容：** `GraphStudio.tsx` 将固定 `w-64` / `w-80` 面板改为容器感知（`@container` 偏窄时自动改为浮层抽屉或默认折叠次要面板，不再把画布挤成 `464px` 缝隙），工具栏搜索框支持 `min-w-0 flex-1 max-w-80`；`DocumentManager.tsx` 工具栏防撞与表格内部横向滚动保护。
- **代码位置：** `lightrag_webui/src/features/graph/GraphStudio.tsx`、`lightrag_webui/src/features/DocumentManager.tsx`
- **预期结果：** `1280×800` 下图谱画布仍保有充足交互面积，文档列表筛选栏不挤叠、不触发整页横向滚动。
- **验证项：** `cd lightrag_webui && bun test src/features/graph/GraphStudio.test.tsx src/features/DocumentManager.test.tsx`
- **状态：** `[x]` 已完成

### Task 2.4: `EvaluationStudio` / `TaskCenter` / `ComparisonModal` Mac 视口适配
- **改动内容：** 按 Phase 0 截图修复评测工坊各子视图顶栏、筛选栏、Tab 换行、考题宽表（`min-w-[960px]` 收敛至内部滚动容器）、`EvaluationComparisonModal` 与 `EvaluationTaskCenter` 底部浮动批操作栏（增加 `max-w-[calc(100vw-2rem)]` 与换行保护），统一将重弹窗 `max-h-[85vh]` 切至 `dvh`。
- **代码位置：** `lightrag_webui/src/features/evaluation/`
- **预期结果：** `1280×800` 浅深双主题下评测工坊不溢出、不叠按钮、浮条不穿边。
- **验证项：** `cd lightrag_webui && bun test src/features/evaluation/`
- **状态：** `[x]` 已完成

### Task 2.5: Phase 2 大屏与 Mac 浅深双主题真实截图复检
- **改动内容：** 对所有已改路由重跑 `bsk` 相同视口 + 深色模式抽检，逐张对比修复前后截图，确认 P0/P1 缺陷清零。
- **代码位置：** 结果追加至 `docs/projects/20261226-webui-responsive-adaptation/verification.md`
- **预期结果：** 全部重点路由浅深双主题 `overlaps=[]`、整页溢出 `0px`、无视觉硬裁切。
- **验证项：** 真实 PNG 逐张审阅记录留档。
- **状态：** `[x]` 已完成

### Task 3.1: 手机端侧滑导航抽屉与 `SiteHeader` 精简
- **改动内容：** `< 1024px` 隐藏常驻 `AppSidebar`，在 `SiteHeader` 左侧补 `☰` 汉堡入口，点击弹出实色不透明左侧滑抽屉（复用 Radix Dialog 或 Sheet 样式，避开淡入半透明残影，支持 Esc / 遮罩关闭与安全区）；精简 `SiteHeader` 移动端右侧可见按钮（次要项收进抽屉或菜单）。
- **代码位置：** `lightrag_webui/src/components/layout/MobileNavDrawer.tsx`、`lightrag_webui/src/features/SiteHeader.tsx`、`lightrag_webui/src/App.tsx`
- **预期结果：** `390×844` / `375×667` 下导航切换顺滑、顶栏零碰撞、触控热区 ≥ `40px`。
- **验证项：** `bsk` 手机端抽屉打开态与关闭态真实截图。
- **状态：** `[x]` 已完成

### Task 3.2: P0（登录、`/workspace`、问答、概览）与 P1/P2 分层降级落地
- **改动内容：** 完成 `LoginPage`、`/workspace`、`RetrievalView`、`DashboardOverview` 的手机端触控与输入栏适配；`DocumentManager` / `ReleaseConsole` 轻量化可读适配；在 `GraphStudio`、`EvaluationStudio`、`EvaluationDiagnosisDrawer` 接入 `DesktopHintBanner`（`< lg` 显示）并保证不爆屏。
- **代码位置：** `lightrag_webui/src/features/` 对应模块
- **预期结果：** 手机端 P0 顺畅、P1 可读、P2 不碎屏且提示清晰。
- **验证项：** 相关单测 + `bun run build`。
- **状态：** `[x]` 已完成

### Task 3.3: Phase 3 手机端（`390×844` / `375×667`）截图复检与真机边界留档
- **改动内容：** 用 `bsk` 模拟 `390×844` 与 `375×667`（含抽屉打开态、问答输入态、P2 提示条态）跑几何探测与逐张看图审阅，如实标注真机未测边界（iOS Safari 地址栏跳动、软键盘顶起、真实刘海/手势条）。
- **代码位置：** 结果追加至 `docs/projects/20261226-webui-responsive-adaptation/verification.md`
- **预期结果：** 全部 P0/P1 页面 `overlaps=[]`、整页溢出 `0px`。
- **验证项：** 真实 PNG 审阅记录 + 真机边界清单。
- **状态：** `[x]` 已完成

### Task 4.1: 全量构建、Workspace 首屏预算校验与文档收口（按需补 Playwright 回归）
- **改动内容：** 在 `sshmy2` 执行 `lightrag_webui` 全量测试、lint、build 与上游 0 侵入检查；如用户确认需要离线/CI 回归，补充独立 Playwright 多视口巡检脚本；同步更新本专项 `README.md` / `tasks.md` / `verification.md`，保持三文件状态完全一致。
- **代码位置：** `lightrag_webui/`、`docs/projects/20261226-webui-responsive-adaptation/`
- **预期结果：** 全量绿灯、无状态矛盾、无遗留临时截图污染 Git。
- **验证项：** 见 [verification.md](verification.md) Final 验收矩阵。
- **状态：** `[x]` 已完成
