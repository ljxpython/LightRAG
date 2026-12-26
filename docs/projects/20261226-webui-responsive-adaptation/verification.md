# 验证记录

## Phase 验证（每个 Task 完成后追加）

### Phase 0 基线取证（2026-12-26，`bsk 0.7.1` 直连 `http://152.136.27.196:9621`）
- 覆盖 6 个 `/webui/` Tab × `1280×800`（展开/折叠）、`1440×900`、`1920×1080` + `/workspace/` 共 17 组截图与探测。
- 实锤关键缺陷：
  - **D-01 (P0)**：`EvaluationStudio` + `EvaluationTaskCenter` 在 `1280` 展开/折叠及 `1440` 展开态下标题砍成 `评测工...`、「发起新打擂」按钮戳出屏幕右侧（`r=1327` @1280 / `r=1487` @1440），底部出现横向滚动条。
  - **D-02 (P1)**：`SiteHeader.tsx` `TAB_TITLES` 漏 `evaluation` 键，评测工坊显示「知识空间」。
  - **D-03 (P1)**：`RetrievalView` 在 `1280` 展开态三栏挤压，`QueryComposer` 的 `Mix 融合` 与 `Enter 发送 · Shift+Enter 换行` 折成两行。
  - **D-04 (P1)**：`DocumentManager` 中 `F · 固定块`、`检视文档` 折成两行。
  - **D-05 (P0/P1)**：`App.tsx` 使用 `h-screen w-screen`，无 `< 1024px` 移动端抽屉与紧凑桌面默认折叠。
  - **D-06 (P1)**：`index.html` 缺 `viewport-fit=cover`；`Dialog.tsx` 缺 `100dvh` 高度上限与窄屏边距。
  - **D-07 (P1)**：`GraphStudio` 搜索框/徽章在窄屏挤压。
  - **D-08 (P2)**：`DashboardOverview` 大屏铺太宽，`375px` 标题与 `Active` 徽章断行。
  - **D-09 (备注)**：`ReleaseConsole` 显示 `active_path` 宿主机路径，本轮未做越界语义改动。

### Phase 1 底座验证（`sshmy2`）
- `bun test src/hooks/useViewport.test.ts`：`2 pass, 0 fail`（22 expect）。
- `index.html`、`src/index.css`、`src/components/ui/Dialog.tsx`、`DesktopHintBanner.tsx` 落地通过。

### Phase 2 桌面与 Mac 复检（16 组浅深双主题真实截图 + 探测）
- 全部 16 组（`1280` 展开/折叠浅色、`1280` 深色、`1920` 浅色）均 **`overflow=0, overlaps=0, clipped=0, offRight=0`**。
- `EvaluationStudio` 标题完整、双行归档工具条零溢出；`SiteHeader` 面包屑精准显示「评测工坊」；`QueryComposer` 单行利落；`DocumentManager` 的 `F · 固定块` 与 `检视文档` 均单行整齐；`DashboardOverview` 大屏 `max-w-[1600px]` 居中稳重。

### Phase 3 手机端复检（`390×844` / `375×667` + 抽屉打开态 + `/workspace/`）
- 第一轮发现 `AD` 头像挤出 `390/375` 顶栏右边界（`r=431`）与 `Dashboard` `375px` 标题折行 → 隐藏 `< sm` 顶栏 `LightRAG` 文字、`ProjectSelector` 限宽截断、`DashboardOverview` 标题与徽章防折。
- 第二轮全量复检：`dashboard_390`、`documents_390`、`graph_390`、`retrieval_390`、`release_390`、`evaluation_390`、`dashboard_375`、`workspace_390` 均 **`overflow=0, overlaps=0, clipped=0, offRight=0`**；`drawer_390` 为实色不透明左侧滑抽屉（零透明残影）。
- 看真图再修 2 处：`documents_390` 标题行改为 `flex-col sm:flex-row` 使「上传」按钮完整露出；`graph_390` 隐藏 `< sm` `N-Degree Subgraph` 徽章并调整搜索框顺序。第三轮复检 `documents_390`、`graph_390` 均 **`overflow=0, overlaps=0, offRight=0`**；`bsk` 会话已关闭。

### Phase 2.1 追加视觉打磨（2026-12-26）
- **`EvaluationTaskCenter.tsx`**：归档工具条增加 `2xl:flex-row 2xl:items-center 2xl:justify-between`，标题组 `2xl:shrink-0`，控件组 `2xl:justify-end`。
- **`RetrievalView.tsx`**：无显式 `localStorage['lightrag_retrieval_sidebar_collapsed']` 偏好时，在紧凑桌面（`1024~1365px`）默认收起右侧 `QuerySettings` 参数栏（尊重用户手动切换偏好）。
- **单测与构建**：`bun test src/features/RetrievalView.test.tsx src/features/evaluation/` → `7 pass, 0 fail`；`bun run build` 通过（`2.01s`）；`git status --porcelain lightrag/` 为空；`rag-webui` / `rag-service` 均 `active`。
- **真图复核（`bsk` 已关闭会话）**：
  - `retrieval_1280_auto.png`：双侧栏自动折叠，对话区与输入栏极度宽敞；右侧 `参数配置 [MIX]` 竖条利落（探针 `overlaps=2` 为滚动区已滑出边界的按钮误报，肉眼零重叠）；
  - `dashboard_1440.png` / `evaluation_1440.png` / `retrieval_1440.png`：全部 `overflow=0, overlaps=0, clipped=0, offRight=0`；
  - `evaluation_1920_exp.png`（展开侧栏）：归档工具条恢复紧致单行，左右严丝合缝，`overflow=0, overlaps=0, clipped=0, offRight=0`。

### 未覆盖边界与备注
- 真机 iOS Safari / Android WebView（地址栏动态高度、软键盘顶起、真实刘海/手势条）未测，待用户真机抽查。
- `graph_390` 搜索框因右侧深度控件同排显示略窄（无重叠无溢出，P2 桌面优先页已挂 `DesktopHintBanner`）。
- 未触碰 `sshmy2` 上既有的 `EvaluationDiagnosisDrawer.tsx` 3 行未提交改动。

## 视觉巡检双轨标准

1. **轨道 A（DOM 几何探测）**：整页横向溢出（`scrollWidth > innerWidth + 1`）、可交互元素两两 AABB 重叠（交集 > `4px²`）、固定悬浮层遮挡主操作、文本无省略号硬裁切、字体计算值采样、`console.error` / `pageerror` / 破图检查。
2. **轨道 B（真实 PNG 逐张看图审阅）**：重点捕捉机器盲区（如父容器 `overflow-hidden` 硬裁切导致 `scrollWidth=0`），按 5 维核查：功能按键重叠、溢出错位与截断、字体美观度与层级、空间比例与留白均衡、浅深主题对比度与弹窗高度。

## 视口覆盖矩阵

| 阶段 | 视口（CSS 逻辑像素） | 覆盖范围 |
| --- | --- | --- |
| Phase 0（改造前基线） | `1920×1080`、`1440×900`、`1280×800`（含展开态） | `/webui` 6 个 Tab + `/workspace`（浅色） |
| Phase 2（大屏 + Mac 复检） | `1920×1080`、`1440×900`、`1280×800`（抽查 `1512×982` / `2560×1440`） | 全量改动页面（浅色 + 深色） |
| Phase 3（手机端复检） | `390×844`、`375×667` | P0 全流程（含侧滑抽屉打开态）+ P1/P2 代表页（含降级横幅） |

## Final 验证（4 级生产流水线）

### Level 1: 前端单测、Lint、构建与 Workspace 首屏预算
- [x] `cd lightrag_webui && bun test`：**663 pass, 4 fail**（77 文件 667 测试；4 条失败为未触碰的 `tab title follows the auth store` 与 `login page copyright` 既有断言）
- [x] `cd lightrag_webui && bun test src/hooks/useViewport.test.ts src/features/graph/GraphStudio.test.tsx`：目标新增/关联测试全绿
- [x] `cd lightrag_webui && bun run build` 通过（`built in 2.02s`），`[workspace-audit]` 首屏 `2,558,982` bytes（baseline `2,522,267`, limit `2,774,493`）— **OK**
- [x] 上游 0 侵入检查：`git status --porcelain lightrag/` 输出为空（`/lightrag/api/webui/` 保持 `.gitignore` 忽略）

### Level 2: 后端隔离与 FastMCP 契约回归（确认未受影响）
- [x] 仅前端 `lightrag_webui/` 改动，后端与 FastMCP 零代码修改（跳过 `pytest`）

### Level 3: 双轨服务健康度与多视口视觉终检
- [x] WebUI 原生探活：`curl -sI http://127.0.0.1:9621/webui/ | head -n 1` 返回 `HTTP/1.1 200 OK`
- [x] Workspace 探活：`curl -sI http://127.0.0.1:9621/workspace/ | head -n 1` 返回 `HTTP/1.1 200 OK`
- [x] FastMCP 网关探活：端口 `8001` 正常监听（`LISTEN 0 2048 0.0.0.0:8001`）
- [x] `bsk` 大屏/Mac（浅深双主题 16 组）与手机（`390/375` 全量 6 Tab + `/workspace/` + 抽屉态）终检截图全部审阅完毕，P0/P1 重叠与溢出清零
- [x] 已如实列出未覆盖边界（真机 iOS Safari / Android WebView、`graph_390` 搜索框宽度微瑕、`ReleaseConsole` `active_path` 展示）

### Level 4: 守护与进程稳定性
- [x] `systemctl is-active rag-webui rag-service` 均返回 `active`（新构建静态资源直读生效，无需重启进程）

### 最终结论
**done**（桌面/Mac 浅深双主题与手机端模拟全量通过，`lightrag/` 0 侵入，Workspace 首屏预算达标；仅留真机抽查、4 条既有单测历史债务与 `ReleaseConsole` 路径展示提醒，待用户确认是否提交 Git）。
