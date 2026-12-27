---
name: ui-design-studio
description: >-
  Structured UI/UX design system lookup (offline BM25) and visual craftsmanship for clinical/scientific
  workbenches, data dashboards, dense tables, forms, CSS design tokens, tabular numerals, and print styles
  (adapted from nextlevelbuilder/ui-ux-pro-max-skill [MIT] and anthropics/skills/frontend-design [Apache-2.0]).
  Activate when creating or revamping visual design systems, semantic CSS tokens, or structured scientific/clinical
  data layouts. Use frontend-engineering-craft for React/Next.js perf and WCAG code architecture, impeccable for
  targeted polish of existing UIs, and design-taste-frontend (taste-skill) for creative public/marketing sites.
---

# UI Design Studio（页面设计与前端视觉精工技能）

本技能融合了 GitHub 两大成熟开源前端/设计技能的核心能力，并已针对本工作区（Windows PowerShell + `.venv` Python 标准库离线环境 + 原生 `browser` 视觉核验子代理）完成本地化适配：

1. **数据驱动设计检索（`ui-ux-pro-max`，MIT）**：内置零第三方依赖的 Python BM25 离线设计搜索引擎（`scripts/search.py` + `data/*.csv`），涵盖 **80 种界面风格、192 组行业配色与推理规则、74 组字体搭配、120 条 UX 与无障碍准则、25 类图表规范与 22 种技术栈指南**。
2. **工作室级审美与反“AI 廉价模板感”准则（`anthropics/frontend-design`，Apache-2.0）**：在写代码前强制确立贴合业务语境的视觉主旨、色彩语义令牌（Design Tokens）、字体层级与空间节奏，杜绝千篇一律的紫色渐变、无意义的等圆角灰影卡片堆砌与粗糙默认表单。

> **职责边界与双轨运行模式（Track 1 / Track 2）**：
> - **本技能专攻**：临床/科研数据工作台、结构化应用 UI 的视觉设计体系、CSS 令牌、中西文表格数字对齐与打印排版（零外部依赖、100% 本地离线）。
> - **协同分工**：React/Next.js 性能与组件架构/WCAG 2.2 AA 工程实现 → `frontend-engineering-craft`；现有界面定向打磨/审查/动效 → `impeccable`；全新对外官网/展示页强创意艺术指导 → `taste-skill`（注册名 `design-taste-frontend`）；后端/TDD/安全 → `fullstack-dev-craft`。
> - **Track 1（轻量微调 — 默认）**：仅调整局部间距、配色、表单对齐或单组件样式时，直接复用既有 `:root` 令牌微调，**不必**重跑完整 `--design-system` 检索，也无需每次做多视口全套截屏。
> - **Track 2（新建页面 / 正式视觉封板）**：新建页面、整站改版或正式交付前，按下方 Step 1 → Step 2 → Step 3 执行离线设计系统检索、四维视觉契约与多视口真实 `browser` 审查。

---

## 一、标准工作流（Design → Tokenize → Build → Visually Critique）

### Step 1：运行本地离线设计搜索引擎（新建页面/重构视觉体系时运行；局部小改可跳过）

使用工作区 Python 直接调用本技能目录下的 `scripts/search.py`（100% 标准库，无需联网或安装额外包）：

```powershell
# 1) 生成产品级完整设计系统建议（--density 1..10 控制间距密度，仪表盘/工作台建议 7-8）
.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py "<product_type> <industry> <keywords>" --design-system --density 8 -p "<Project Name>"

# 2) 直接导出标准 CSS 变量令牌（:root Custom Properties）或 W3C DTCG JSON
.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py "<query>" --design-system --tokens css

# 3) 按专项域精准检索（domain: product | style | color | typography | ux | chart | icons | landing | web | google-fonts | gsap | react）
.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py "medical clinical hospital EHR" --domain product -n 3
.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py "complex form dense table accessibility" --domain ux -n 5

# 4) 按前端技术栈检索实现细则（stack: html-tailwind | react | vue | nextjs | shadcn 等）
.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py "sticky table focus ring" --stack html-tailwind
```

> **专业判断红线**：检索结果是推荐参考而非盲目照搬指令。例如医疗临床决策支持（CDSS）、科研数据工作台或高龄友好界面必须优先选择 **高对比无障碍（WCAG AA ≥ 4.5:1）+ Swiss 结构化高信息密度风格**，主动剔除低对比度的 Neumorphism（新拟态）或花哨娱乐风配色。

### Step 2：确立四维视觉契约（Anti-Slop Studio Pass）

动笔修改 HTML/CSS/JS 前，先明确以下四项设计决策（详见 [upstream-anthropic-frontend-design-SKILL.md](./references/upstream-anthropic-frontend-design-SKILL.md)）：

1. **色彩语义系统（Semantic Color Tokens）**：
   - 严禁在组件样式里到处散落裸十六进制色值；必须在 `:root` 统一定义背景层（`--bg-canvas` / `--surface-card` / `--surface-subtle`）、品牌与主操作色（`--brand-900` / `--primary`）、文字层级（`--text-strong` / `--text-body` / `--text-muted`）、语义状态色（危急红/警示琥珀/安全绿/溯源青）及焦点环（`--focus-ring`）。
   - 医疗/学术场景避免廉价 AI 紫粉渐变；使用沉稳深海学术蓝（`#0F2942` / `#183A6A`）+ 诊断青（`#0D9488`）+ 药典琥珀/警戒红形成清晰临床直觉。
2. **中西文混排与数字对齐排版（Typography & Tabular Numerals）**：
   - 中文界面显式设置高质量字体栈（`"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", "Microsoft YaHei", system-ui, sans-serif`），代码/哈希/批准文号使用等宽字体栈。
   - **关键细节**：所有剂量毫克数、统计指标（ROR / IC025 / OR / F1 / 百分比）、表格数字、时间轴刻度一律启用 `font-variant-numeric: tabular-nums;`，确保纵向小数点与位数严丝合缝对齐。
3. **空间层次与信息结构（Structure as Information）**：
   - 用清晰的分区眉题、左边框语义色条、紧凑的徽章（Chip/Pill）与留白分组传达临床/业务逻辑，而不是给每个盒子套完全相同的粗边框与重阴影。
   - 序号标记（`01 / 02 / 03` 或步骤条）仅用于真正存在先后流程的操作（如“录入药箱 → 核对穿透 → 签发归档”）。
4. **交互反馈、无障碍与打印适配（UX, A11y & Print）**：
   - 所有可点击按钮、药丸筛选器、时间轴节点必须具备清晰的 `:hover`、`:active` 与键盘 `:focus-visible` 高亮环（切勿 `outline: none` 后不补焦点环）。
   - 风险等级绝不仅靠颜色区分，必须同时附带明确文字标签与语义图标（SVG / 符号）。
   - 表单控件必须有可见 `<label>`；空状态（Empty State）与未保存变更（Dirty State）应给出明确下一步引导文案。
   - 涉及导出/打印的医疗与科研页面必须完善 `@media print` 样式（隐藏导航操作栏、白底高对比黑字、防止卡片被分页截断 `break-inside: avoid`）。

### Step 3：真实浏览器视觉自检（Visual Self-Critique — Track 2 必做 / Track 1 视改动按需）

新建页面、整站改版或进入 Track 2 正式交付封板前，启动本地服务并调用 Antigravity 原生 **`browser` 子代理**（或截图工具）在真实视口下检查（Track 1 仅改局部 token/字号/间距且无布局变动时，可留待封板前集中截屏）：
- 首屏主次层次是否一眼可辨？操作主按钮（Primary CTA）是否突出？
- 密集表单、长药名、多列数据表在常见桌面宽度（`1440×900`、`1280×800`）及窄屏下是否出现文字截断、折行孤字或横向溢出？
- 切换各 Tab、展开抽屉/弹窗、悬停时间轴节点时状态过渡是否自然克制（尊重 `prefers-reduced-motion`）？

---

## 二、按需进阶参考文件（Progressive Disclosure）

- 上游 `ui-ux-pro-max` 完整工作流说明：[upstream-ui-ux-pro-max-SKILL.md](./references/upstream-ui-ux-pro-max-SKILL.md)
- 上游 Anthropic `frontend-design` 审美与文案指南：[upstream-anthropic-frontend-design-SKILL.md](./references/upstream-anthropic-frontend-design-SKILL.md)
- 许可证与固定版本指纹：`LICENSE-ui-ux-pro-max-MIT.txt`、`LICENSE-anthropic-frontend-design-Apache-2.0.txt`、`UPSTREAM_PROVENANCE.json`
- **本地覆盖说明（Local Overrides）**：`upstream-ui-ux-pro-max-SKILL.md` 中引用的 `python "${CLAUDE_PLUGIN_ROOT}/.claude/skills/ui-ux-pro-max/scripts/search.py"` 在本工作区统一映射为 `.\.venv\Scripts\python.exe -B -X utf8 .agents\skills\ui-design-studio\scripts\search.py`（加 `-B` 防止残留 `__pycache__`）。
