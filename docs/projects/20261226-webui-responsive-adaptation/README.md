# LightRAG WebUI 多分辨率适配与视觉巡检专项

- **时间：** 2026-12-26
- **目标：** 为 `lightrag_webui` 建立基于 Tailwind CSS v4 原生容器查询的防复发响应式底座，并按“先大屏/Mac（`1920/1440/1280`），后手机端（`390/375`）”顺序完成全站适配与 `bsk` 真实截图双轨视觉验收。
- **影响模块：** `lightrag_webui/`（`index.html`、`src/index.css`、`src/App.tsx`、`src/components/layout/`、`src/components/ui/Dialog.tsx`、`src/hooks/`、`src/features/`）及 `docs/projects/20261226-webui-responsive-adaptation/`
- **状态：** **已完成（done — 仅剩真机 iOS/Android 抽查与 4 条既有历史单测待另案处理，未执行 Git 提交）**

## 核心承诺

- **平台端改动：** 0 行代码修改（不改动 `ai-agent-platform`，完全兼容 FastMCP 与 `_ResultV2` 契约）
- **上游侵入度：** 0 行代码侵入（`lightrag/` 官方源码保持纯净；`.gitignore` 第 86 行已忽略 `/lightrag/api/webui/`，`git status --porcelain lightrag/` 保持为空）
- **零新增运行时依赖：** `lightrag_webui` 已采用 React 19 + Vite 8 + Tailwind CSS 4.3（`@tailwindcss/vite`），原生内置 `@container` / `@lg:` 容器查询，**不引入** `@tailwindcss/container-queries`；`tailwind.config.js` 为未加载旧文件，所有令牌与规则统一写入 `src/index.css`
- **守住 Workspace 首屏预算门禁：** 严禁破坏 `vite.config.ts` 中 `workspaceFirstLoadAuditPlugin()` 规则（重型管理模块不得进入 `workspace.html` 静态闭包，总字节数不得突破 `workspace-first-load-baseline.json` `2,522,267` bytes +10% 上限）

## 与隔壁 `ai-agent-platform` 方案的关键差异

| 维度 | `ai-agent-platform` | 本项目 `lightrag_webui` |
| --- | --- | --- |
| 前端技术栈 | Vue 3 + Tailwind CSS 3.4 | React 19 + Vite 8 + Tailwind CSS 4.3 |
| 容器查询方案 | 需装 `@tailwindcss/container-queries` | Tailwind v4 原生内置，0 新增依赖 |
| 样式配置入口 | `tailwind.config.js` + `src/styles/index.css` | 仅 `src/index.css`（`tailwind.config.js` 不被构建读取） |
| 入口拓扑 | 单 SPA 壳层 | 双入口：`index.html`（`/webui` 管理端，缺 `viewport-fit=cover`）+ `workspace.html`（`/workspace` 极简问答端，已配 `viewport-fit=cover` 与 `h-dvh`） |
| 额外硬约束 | 无首屏字节阻断 | `workspaceFirstLoadAuditPlugin()` 强制审计首屏闭包与 +10% 预算 |
| 文档组织 | 4 篇专题（存在 README 与任务状态滞后风险） | 严格使用 `plan-project` 三件套（`README.md` / `tasks.md` / `verification.md`），单一事实源 |

## 源码预审已实锤的痛点

1. **壳层缺少视口感知与移动端抽屉**：`src/App.tsx` 使用 `h-screen w-screen`，仅通过 `localStorage` 控制 `sidebarCollapsed`；`AppSidebar`（`w-60 xl:w-64` / `w-16 xl:w-18`）在 `< 1024px` 下依然常驻占宽，在 `1280×800` 展开态压缩主工作区。
2. **管理端入口缺安全区**：`index.html` 缺失 `viewport-fit=cover`（对比 `workspace.html` 已具备）。
3. **顶栏挤爆与小 Bug**：`src/features/SiteHeader.tsx` 左侧写死 `min-w-[200px]`，叠加中间检索条、Guest 徽章与右侧 `ProjectSelector`/版本号/GitHub/`AppSettings`/`UserAccountMenu`，窄屏必挤；顺带发现 `TAB_TITLES` 漏了 `evaluation` 键（切到评测工坊会退回「知识空间」）。
4. **图谱三栏压死画布**：`src/features/graph/GraphStudio.tsx` 左面板 `w-64` + 右详情 `w-80`（共 `576px`），再加 `AppSidebar` `240px`，在 `1280×800` 下中间画布仅剩约 `464px`；顶栏搜索框 `w-64 md:w-80` 缺少收缩保护。
5. **弹窗无矮屏与安全区保护**：`src/components/ui/Dialog.tsx` 缺少 `max-h-[calc(100dvh-...)] overflow-y-auto`；`EvaluationStudio`、`EvaluationTaskCenter`、`DatasetPanoramaView`、`PipelineMonitor` 多个弹窗硬写 `sm:max-w-[680~760px]` 与 `max-h-[85vh]`。
6. **重表格与浮动操作条溢出风险**：`EvaluationStudio.tsx` 写死 `min-w-[960px]`，`EvaluationTaskCenter.tsx` 底部浮动批操作栏 `fixed bottom-6 left-1/2 -translate-x-1/2` 在窄屏易溢出。
7. **缺少容器宿主与大屏收口**：主工作区容器未挂载 `@container`；`DashboardOverview.tsx` 大屏（`1920/2560`）无合理 `max-w` 阅读收口；`SiteHeader` 与 `AppSidebar` 存在部分冗长中英文混排。

## 手机端建议分层（待用户确认）

| 分层 | 页面 / Tab | 手机端（`390×844` / `375×667`）标准 |
| --- | --- | --- |
| **P0 完整好用** | `LoginPage`、`/workspace` 问答端、`RetrievalView`（智能问答）、`DashboardOverview`（概览）、移动端侧滑导航抽屉 | 全功能顺畅操作、无横向溢出、触控热区 ≥ `40~44px`、`dvh` + 安全区保护 |
| **P1 轻量可读** | `DocumentManager`（知识资产）、`ReleaseConsole`（版本发布）、`EvaluationTaskCenter` 任务摘要 | 关键信息卡片化或带明确滑动提示的内部滚动表格，次要操作收纳 |
| **P2 桌面优先** | `GraphStudio`（Sigma 图谱画布 + 左右双面板）、`EvaluationStudio`（`960px` 考题表与多维 PK 大弹窗）、`EvaluationDiagnosisDrawer` | 不崩、不整页溢出，提供轻量可关闭的桌面端操作建议横幅 |

## 方案概述（五层防复发底座 + 分阶段闭环）

1. **Shell 统一承接视口差异**：`App.tsx` / `AppSidebar.tsx` / `SiteHeader.tsx` 独占处理 `100dvh`、安全区、`@container` 宿主挂载、紧凑桌面（`1024~1365px`）首次进入默认折叠侧边栏（尊重手动切换偏好），以及 `< 1024px` 实色不透明侧滑抽屉。
2. **原生 Tailwind v4 容器查询原语**：在 `src/index.css` 中定义少量语义化令牌（流体页标题、`.lr-content-container`、`.lr-safe-top/bottom`、`.lr-responsive-grid`），按需沉淀轻量 `SplitPane` / `DesktopHintBanner`（注意避免将管理端重模块引入 `workspace` 入口）。
3. **视口分档 Hook**：新增零依赖的 `src/hooks/useViewport.ts`（基于 `window.matchMedia`，输出 `mobile | tablet | compact-desktop | desktop | wide`、`isMobile`、`isCompactDesktop`、`isWide`），附带 `bun test` 边界单测。
4. **双轨视觉巡检闭环**：优先使用本机已就绪的 `bsk 0.7.1`（`browser-skill`）执行 **DOM 几何探测（整页溢出、AABB 碰撞、悬浮遮挡、无省略号裁切、字体层级采样、console 报错）+ 真实 PNG 逐张看图审阅**；特别警惕父容器裁剪导致 `scrollWidth=0` 的机器盲区。
5. **实施顺序**：
   - Phase 0：基线取证（`1920/1440/1280` 展开与折叠双态截图，落盘缺陷清单 D-01~）
   - Phase 1：底座护栏（`useViewport`、`src/index.css` 令牌、`index.html` 安全区、`Dialog` 矮屏保护）
   - Phase 2：大屏 + Mac 重点页整改与浅深双主题复检（壳层 → `DashboardOverview` → `RetrievalView` / `/workspace` → `GraphStudio` → `DocumentManager` → `ReleaseConsole` → `EvaluationStudio`）
   - Phase 3：手机端适配与 `390/375` 模拟复检（含侧滑抽屉、`/workspace`、P1/P2 降级与真机边界留档）
   - Phase 4：按需固化 Playwright 多视口离线回归脚本、全量测试构建、更新文档收口

## 已确认决策与收口边界（2026-12-26）

1. **巡检目标环境**：直连 `sshmy2` 现网 `http://152.136.27.196:9621`（自动复用 Chrome 已有登录态）。
2. **手机端分层**：按 P0/P1/P2 分层落地。
3. **巡检工具**：本轮使用 `bsk 0.7.1` 完成基线与复检闭环；离线 Playwright 回归脚本按需另案固化。
4. **未越界改动项 / 已知边界**：
   - 未触碰 `sshmy2` 上 pre-existing dirty 文件 `EvaluationDiagnosisDrawer.tsx`（3 行文案改动）、`evaluation/diagnosis/agent.py`、`tests/test_eval_diagnosis.py`；
   - `bun test` 全量 663/667 pass，4 条失败为未触碰的 `title` 与 `LoginPage` 历史断言；
   - `ReleaseConsole` 页面显示 `active_path` 宿主机路径，已另作提醒，本轮未做后端/文案越界改动；
   - `graph_390` 搜索框因同排右侧控件占宽略短（零重叠零溢出，P2 桌面优先页已挂提示横幅）；
   - 真机 iOS Safari / Android WebView（软键盘顶起、地址栏动态高度、真实刘海/手势条）待用户真机抽查。
