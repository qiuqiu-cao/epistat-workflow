# 项目技能地图与双轨运行模式指南（Skill & Mode Router）

医学论文由用户用 Gemini 撰写和改写。两轨均由 GPT 完成科研、证据整理与回稿核实，任何写作工具仅作本地核查参考。

本指南统一管理当前工作区全部 **11 项项目级技能**（科研论文 3 项 + 软件前端 5 项 + 学术演示 3 项）及 **12 项本机辅助科研技能**，核心目标是：**探索与迭代阶段轻快零摩擦，立项与交付阶段严谨可审计，同类技能分工清晰不打架**。

---

## 一、全项目统一双轨模式（Two-Track Operating Modes）

所有科研阶段与软件/前端开发统一采用同一套双轨心智模型：

| 轨道 | 默认定位 | 典型场景 | 轻/重边界 |
|---|---|---|---|
| **Track 1 · 轻探索 / 快迭代（Explore / Fast Iterate）** | **日常对话默认态** | 选题头脑风暴、快速文献摸底、单图调试、论文证据局部核对、审稿意见快诊、前端局部重构、小工具原型 | **零强制目录、零巨型 JSON 填表、零繁琐路由包仪式**；用精简 Markdown 卡片/对话快速推进 |
| **Track 2 · 正式立项 / 交付封板（Commit / Ship Gate）** | **确认立项或上线定稿时开启** | 正式研究立项、formal 模拟与实证分析、投稿/大修返修包导出、答辩 PPT 定稿、完整 Web/CLI 应用上线 | 执行交付对象适用的全部指纹与审计要求（`research_ideas.py validate`、`epistat plan-review`、`export_manifest` + 逐页视觉核验、全量 `pytest` + 真实 `browser` 截图、单最佳版本清理） |

> **4 条永不关闭的底线（即使在 Track 1 也永远生效）**：
> 1. 绝不编造数字、DOI/PMID、文献结论或模拟/实验结果；
> 2. 绝不把 `smoke/demo`、元数据检索或无命中当成正式结论/全文已读/原创证明；
> 3. 绝不私自篡改 R 统计核心（权重、层、PSU、有限自由度、MI 合并与失败分母）；
> 4. 绝不外传私有受试者数据或未发表稿件。

### 科研 7 阶段双轨速查

| 阶段 | Track 1（轻探索·默认） | Track 2（正式立项/交付封板） | 主技能 / 辅助技能 |
|---|---|---|---|
| `idea`（选题） | 按需判断单题或比较方向，涉及原创性时查重，思考卡可选 | 冻结 `initial_pool.json` + 全量 `radar scan/snowball/check-overlap --semantic` + `research_ideas.py validate` + 独立审查 | `epistat-research`（`idea_discovery.md`） |
| `literature`（文献） | 针对问题快检关键文献与 1–3 篇锚点精读（明确标注 `metadata_only` vs `abstract` vs `fulltext`） | `epistat literature <study> --query` + `review_matrix.csv` + `claim_support.csv` + 本地混合索引 `index/search/context` | `epistat-research` |
| `protocol`（方案） | 快速框定目标量、抽样设计要素与最小可行模拟草图 | 完整 `study.yaml` / `formal_plan` + MCSE 精度估算 + `epistat plan-review` | `epistat-research` |
| `experiment`（实验） | `smoke` / 单脚本探索诊断（显式标为 demo/exploratory，绝不据此宣称 MAR/因果） | `epistat simulate <study> --profile formal --review <id>` + 失败计入分母 + 独立 R 参考核对 + 运行快照 | `epistat-research` |
| `figures`（图表） | 单脚本快速调图（必须绑真实结果文件，禁止虚构误差线） | 全部主/附图脚本绑定运行与 SHA + 逐图分辨率/字体/标签视觉检查 | `epistat-research` |
| `writing`（写作） | 段落与摘要证据审查、基金 Specific Aims 打磨 | 全稿论断-证据绑定 + `export_manifest.json` + Word 导出与逐页视觉验收 | `epistat-research` + `academic-paper-craft` |
| `review`（审阅与返修） | 审稿意见原子拆解、补实验优先级快诊与回复草稿 | 完整 `Response to Reviewers` + 修改行号对照 + 真实补算运行绑定 + 独立上下文复核 | `epistat-research`（主：科学/统计/报告审阅） + `academic-paper-craft`（辅：审稿意见逐条返修） |

---

## 二、11 项项目级技能分工矩阵（彻底消除触发冲突）

### A. 科研与论文（3 项）
| 技能名 | 路径 | 职责边界 | 核心开源来源（固定版本） |
|---|---|---|---|
| `epistat-research` | `.agents/skills/epistat-research/` | 流行病与卫生统计全生命周期协调（7 阶段路由、双模式选题、R/Python 统计契约、证据与正式门禁） | 15 项固定来源见 `config/research_skills.json` + 8 项选题方法见 `config/idea_methods.json` |
| `ccfa-skills` | [项目入口](../.agents/skills/ccfa-skills/SKILL.md) | 选题发展与质疑、论点与实验匹配、范文拆解、证据审计、跨轮审稿，按需选择 | `mikubaka88/CCFA-Skills`（MIT） |
| `academic-paper-craft` | `.agents/skills/academic-paper-craft/` | **论文回稿核查与更正依据**、**NIH/NSF/国自然基金文本打磨**、段落论断-证据对齐、**期刊审稿意见逐条返修策略与回复**（亦已接入 `research_skill_advisor.py` 的 `peer_review_rebuttal` 事实） | `AIScientists-Dev/academic-humanizer` (MIT)、`xiongqi123123/awesome-rebuttal` (MIT)、`WenyuChiou/academic-writing-skills` (MIT) |

*(另有 12 项本机全局科研辅助技能登记在 `config/research_skill_advisor.json`，按需用 `scripts/research_skill_advisor.py recommend --stage <阶段> --fact <事实>` 调用，详见 `docs/research_skill_advisor.md`。)*

### B. 软件与前端开发（5 项 — 代码工程与视觉审美严格分层）
| 技能名 | 路径 | 职责边界（互不抢活） | 核心开源来源（固定版本） |
|---|---|---|---|
| `fullstack-dev-craft` | `.agents/skills/fullstack-dev-craft/` | **后端、API 契约、安全加固、TDD、根因调试、代码简化、质疑复核、本地服务/浏览器 E2E 闭环** | `obra/superpowers` (MIT)、`addyosmani/agent-skills` (MIT)、`anthropics/skills/webapp-testing` (Apache-2.0) |
| `frontend-engineering-craft` | `.agents/skills/frontend-engineering-craft/` | **前端代码架构、React/Next.js 70 条性能规则、组合式组件、状态管理、WCAG 2.2 AA 无障碍工程实现** | `vercel-labs/agent-skills` (MIT)、`addyosmani/agent-skills` (MIT) |
| `ui-design-studio` | `.agents/skills/ui-design-studio/` | **临床/科研数据工作台与结构化系统视觉设计**（离线 BM25 设计检索 + CSS Tokens + 表格等宽数字 + 打印样式） | `nextlevelbuilder/ui-ux-pro-max-skill` (MIT)、`anthropics/skills/frontend-design` (Apache-2.0) |
| `impeccable` | `.agents/skills/impeccable/` | **现有界面的 23 项定向打磨/审校/精简/加固/动效/文案命令**（`polish`/`critique`/`audit`/`harden`/`distill`/`animate` 等） | `pbakaus/impeccable` v4.8.0 |
| `taste-skill`（注册名 `design-taste-frontend`） | `.agents/skills/taste-skill/` | **全新对外展示页/官网/作品集的强创意视觉艺术指导**（247 佳作版式库 + 真实浏览器反套路巡检；目录名 `taste-skill`，frontmatter 注册名为 `design-taste-frontend`） | `Leonxlnx/taste-skill` v2 |

### C. 学术与演示文稿（3 项）
| 技能名 | 路径 | 职责边界 | 适用提醒 |
|---|---|---|---|
| `ppt-effects` | `.agents/skills/ppt-effects/` | **学术答辩 PPT 与 `epistat export` 数字/引用溯源一键桥接**（学术导航 0 & 模板 1–6 + 17 动效 + LibreOffice 无头渲染） | 科研正式汇报首选；已接入 `research_skill_advisor.json` (`academic_presentation`) |
| `ppt-master` | `.agents/skills/ppt-master/` | **高自由度原生 PPTX 从零创作、既有 PPT 美化与母版模板构建**（MIT） | 非固定导航骨架的定制演示/课程课件首选 |
| `open-kimi-ppt` | `.agents/skills/open-kimi-ppt/` | **仅限本机离线逆向拆解 `.pptx` 为 YAML (`.pptd`) 与 127.0.0.1 可视化原型编辑** | 含非正式授权前端资产，**仅限个人离线原型/逆向分析**；正式提交用 `ppt-effects` 或 `ppt-master` |

---

## 三、本机 Windows 运行时实用提示

- **Python 统计环境**：统一用 `.\.venv\Scripts\python.exe` 或 `scripts\run.cmd`（绝不向 `.venv` 装 PPT/文档依赖）。
- **Python 文档运行时**：PPT/Word/Pillow/PyYAML 脚本使用 `config/tool_runtime.json` 登记的文档 Python，保持与统计环境隔离。
- **Node.js 运行时**：本机系统 PATH 已安装 `node` v24.11.1（`C:\Program Files\nodejs\node.EXE`），可直接驱动 `taste-skill`（`node .agents/skills/taste-skill/scripts/draw.mjs ...`）及 `open-kimi-ppt` 本地导出；`config/tool_runtime.json` 中的 `node` 路径亦保留给内置文档工具链。
- **`impeccable` Windows 提示**：首次调用 `.agents\skills\impeccable\scripts\impeccable.cmd` 若无本地二进制，按其 `SKILL.md` 的 *Launcher unavailable* 规则可直接读取 `PRODUCT.md`/`DESIGN.md` 与 `reference/craft-floor.md` 离线执行，无需联网强下二进制。
- **技能指纹自检**：运行 `.\.venv\Scripts\python.exe -m pytest tests/test_project_skills_integrity.py -q` 与 `.\.venv\Scripts\python.exe scripts/research_skills.py doctor --deep` 可一键验证全部项目技能的 YAML 头、许可证、SHA-256 与顾问登记一致性。
