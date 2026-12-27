---
name: frontend-engineering-craft
description: >-
  Modern frontend code architecture, React/Next.js performance optimization (70 Vercel rules),
  compound component composition, state management, and WCAG 2.2 AA accessibility engineering
  skill (adapted from vercel-labs/agent-skills [MIT] and addyosmani/agent-skills [MIT]).
  Activate when architecting or refactoring frontend code, optimizing waterfalls/bundles/re-renders/CWV,
  designing reusable component APIs, fixing keyboard/ARIA/screen-reader accessibility, or auditing
  frontend engineering quality. Focuses on frontend code engineering rather than visual art direction.
---

# Frontend Engineering Craft（现代前端代码架构、性能与无障碍工程技能）

本技能精选并本地化适配了 GitHub 两大顶级开源前端工程技能库（均显式 **MIT** 许可，合计 154k+ Stars）：
1. **`vercel-labs/agent-skills`（MIT，34.8k★）**：
   - `react-best-practices`：8 大优先级共 **70 条实战性能规则**（消除请求瀑布流 → 缩减包体积 → 服务端/RSC 性能 → 客户端数据请求 → 重渲染优化 → 渲染与水合 → JS 热路径）。
   - `composition-patterns`：组合式组件架构（Compound Components、状态提升、React 19 API），彻底消灭布尔属性爆炸（Boolean Prop Proliferation）。
2. **`addyosmani/agent-skills`（MIT，119.9k★）**：
   - `frontend-ui-engineering`：组件文件共置、容器/展示分离、最简状态管理阶梯（Local → Lifted → URL → Server Cache → Global Store）。
   - `accessibility-engineering`：工程级 **WCAG 2.2 AA** 审计与修复（语义标签、键盘导航与焦点陷阱、ARIA 实时播报、对比度、减少动效偏好）。
   - `performance-optimization`：先测量再优化原则（Core Web Vitals: LCP / INP / CLS、长列表虚拟化或 `content-visibility`、延迟加载）。

---

## 一、与本工作区其余 4 个软件/前端技能的清晰边界

| 任务重心 | 首选技能 | 说明 |
|---|---|---|
| **前端代码架构、React/Next.js 性能、状态管理、WCAG 2.2 AA 工程实现** | **`frontend-engineering-craft`（本技能）** | 管代码结构、速度、状态流与可访问性实现 |
| 后端 API、安全加固、TDD、根因调试、代码简化、本地服务/浏览器闭环 | `fullstack-dev-craft` | 管全栈工程纪律、安全与验证闭环 |
| 临床/科研数据工作台与结构化系统视觉设计（离线 BM25 + CSS Tokens） | `ui-design-studio` | 管结构化界面视觉体系、表格数字对齐与打印 |
| 现有界面的定向审美精修、审校、动效、文案与加固 | `impeccable` | 管现有 UI 的 23 项专项打磨命令 |
| 全新对外展示页/官网/作品集的强创意视觉艺术指导 | `taste-skill` (`design-taste-frontend`) | 管对外展示页的原创版式与画廊级审美 |

---

## 二、双轨运行模式（快速搭建 vs 上线前工程体检）

### 模式 1：快速搭建 / 局部重构（Fast Build / Surgical Refactor — 默认）
- **零摩擦规则**：写或改前端代码时直接落笔干净实现，不额外强建冗长架构文档；默认自动守住以下 **6 条高收益工程红线**：
  1. **消除瀑布流（CRITICAL）**：相互独立的异步请求必须 `Promise.all()` 并行，廉价同步条件判断放在 `await` 之前；
  2. **拒绝布尔属性汤**：超过 2–3 个互相耦合的 `is*`/`show*`/`variant` 布尔 prop 时，立刻改用组合插槽 / Compound Component；
  3. **最小状态阶梯**：能派生的值直接在渲染期计算（禁用多余 `useEffect` 同步派生状态）；筛选/分页放 URL `searchParams`；严禁超过 3 层 prop drilling；
  4. **禁止组件内定义组件**：绝不在父组件函数体内声明子组件（会导致每次渲染卸载重建 DOM 与丢失焦点）；
  5. **默认键盘与语义无障碍**：交互元素用原生 `<button>` / `<a>` 而非 `<div onClick>`，表单必有可见 `<label>`，保留 `:focus-visible`，弹窗管理焦点与 `Esc` 关闭；
  6. **原生轻栈优先**：本工作区很多科研/临床小工具采用零构建原生态 HTML/CSS/JS + Python WSGI，**绝不为了用 React 规则而强行引入重型框架**——其中的并发、DOM 批处理、URL 状态、事件委托与 WCAG 2.2 AA 准则同样直接适用于原生 JS！

### 模式 2：上线前前端工程体检（Frontend Ship Gate — 交付封板）
1. **性能与包体积排查**：按 [vercel-react-best-practices-skill.md](./references/vercel-react-best-practices-skill.md) 优先级从 CRITICAL（`async-*`、`bundle-*`）查到 MEDIUM（`rerender-*`、`rendering-*`），结合 [addy-performance-optimization.md](./references/addy-performance-optimization.md) 实测瓶颈，不做盲目微优化；
2. **WCAG 2.2 AA 工程核验**：对照 [addy-accessibility-engineering.md](./references/addy-accessibility-engineering.md) 核查键盘 Tab 顺序、焦点环、ARIA 属性、错误信息关联（`aria-describedby`）与 `prefers-reduced-motion`；
3. **真实浏览器与项目测试验收**：运行项目已有构建/测试命令（不擅自安装额外测试框架），并通过 `browser` 子代理在真实桌面与窄屏视口核验渲染、控制台零报错与完整交互。

---

## 三、按需查阅上游原文参考（`references/`）

> **渐进式披露**：仅在遇到具体工程问题时按需读取对应参考，不要一次把 100KB+ 全部规则加载进上下文。

- React/Next.js 70 条性能规则索引：[vercel-react-best-practices-skill.md](./references/vercel-react-best-practices-skill.md)（完整展开示例见 [vercel-react-best-practices-rules.md](./references/vercel-react-best-practices-rules.md)）
- React 组合式组件与状态架构：[vercel-composition-patterns-skill.md](./references/vercel-composition-patterns-skill.md)（完整展开示例见 [vercel-composition-patterns-rules.md](./references/vercel-composition-patterns-rules.md)）
- 通用前端工程架构与状态阶梯：[addy-frontend-ui-engineering.md](./references/addy-frontend-ui-engineering.md)
- WCAG 2.2 AA 无障碍工程审计与修复：[addy-accessibility-engineering.md](./references/addy-accessibility-engineering.md)
- 先测量再优化的性能工程指南：[addy-performance-optimization.md](./references/addy-performance-optimization.md)
- 许可证与固定版本指纹：`LICENSE-vercel-agent-skills-MIT.txt`、`LICENSE-addyosmani-agent-skills-MIT.txt`、`UPSTREAM_PROVENANCE.json`

---

## 四、上游原文参考的本工作区覆盖边界（Local Overrides）

`SKILL.md` 与仓库根目录 `AGENTS.md` 始终优先于 `references/` 中的上游原文摘录：
1. **禁止无授权联网下载包或执行不存在的 Bash 脚本**：严禁执行 `addy-accessibility-engineering.md` 与 `addy-performance-optimization.md` 中出现的 `npx --yes @axe-core/cli`、`npx --yes pa11y`、`npx bundlesize`、`npx --package=@lhci/cli` 及未引入的 `bash skills/accessibility-engineering/scripts/audit-a11y.sh`；本工作区在离线环境下使用项目已有工具链 + 原生 `browser` 子代理完成键盘顺序、焦点环、ARIA、对比度与多视口实检。
2. **展平路径与未引入子文件映射**：Vercel 上游原文中提到的 `rules/*.md` 与 `AGENTS.md` 已汇总为本目录下的 [vercel-react-best-practices-rules.md](./references/vercel-react-best-practices-rules.md) 与 [vercel-composition-patterns-rules.md](./references/vercel-composition-patterns-rules.md)（切勿与仓库根目录 `AGENTS.md` 混淆）；Addy 上游摘录中未引入的相对链接（`references/optimization-patterns.md`、`../../references/*-checklist.md`、`../../agents/*`）忽略死链，不视为阻断。
