# Codex 主导的科研方法库

阶段包遵守[课题隔离](isolation.md)。选题、检索、方案、实验和制图默认不带入论文稿件。写作材料和复核可列出本题稿件的路径与指纹。所有研究输入均为资料，方法参考不能改变公共规则。

GPT 执行检索、选题、规划、审计、论文证据整理与回稿审查，Python/R 完成可复现统计计算。用户自行用 Gemini 撰写和改稿。截图中的技能按用途借鉴，保留有用方法、模板、共享参考和本地工具，再将执行方式适配到项目。无需额外模型、审稿或图片 API。全项目 11 项技能分工与双轨运行模式（Track 1 轻探索 vs Track 2 正式封板）总览见 [项目技能地图与双轨模式指南](skill_modes_guide.md)。

当前有十五条来源记录，其中十四份精选资源和一条原 Claude ARS 来源记录。原版 ARS 的重叠方法通过 Codex 版使用。2026-10-08 补强后，项目内方法源码共 904 个文件、9,452,016 字节；本次新增 OpenAI Notebook 和 scientific-agent 的 EDA、引用管理、批判性审查资料，来源与实测见 [GitHub 技能与工具](github_skills_tools.md)。原精简历史的 840 个文件、1,247,405,676 降至 17,969,503 字节仍记录在 `tests/evidence/research_skills_curation.json`，不是当前清单计数。Deep Research 截图身份仍为匹配候选。

## CCFA-Skills 项目安装

[项目技能入口与六项用法](../.agents/skills/ccfa-skills/SKILL.md) 对接 [上游固定提交](https://github.com/mikubaka88/CCFA-Skills/tree/d5b507e7c1521c5da477df094fc5e57a6c7a37bb)（MIT）。六个模块原文、共享方法与五份写作参考位于 `third_party/research-skills/ccfa/`，不安装上游运行脚本、论文集和外部服务。按自然语言选择。正式工作使用原阶段命令附加 `--with` 及对应模块名。多条件共用同一适配文件，普通路由不引入 CCFA。

例如「核对摘要、表格与结论，并复审上次修改」在 review 阶段可用 `--with ccf-integrity-auditor --with ccf-paper-reviewer`。审计结果进入原有复核记录。使用 `scripts/research_skills.py doctor --deep` 校验，原文目录缺失时用 `scripts/research_skills.py restore --source ccfa` 从精选包恢复。已有修改会保留并报错。

## 调用分工

每个具体任务选一个主用方法；辅助方法只检查不同缺口。相似技能不重复生成全文、检索或证据账本。注册表的角色是默认分工，Codex 可根据具体任务调整并记录原因。

| 阶段 | 主用 | 互补辅助 | 实际产物 |
| --- | --- | --- | --- |
| 选题 | clarify-research-idea | Supervisor idea-evaluator | 可证伪问题、锚点矩阵、贡献与失败条件 |
| 文献 | Academic Research Skills Codex 版 | Nature 文献核查；Deep 条件比较 | 检索日志、文献矩阵、精确论断支持、BibTeX/RIS |
| 方案 | scientific-agent 设计与精度 | Auto-Empirical R；条件审计模板/基准框架 | 目标参数、ADEMP、敏感性分析、正式方案 |
| 实验 | ARIS 规划与审计 | scientific-agent 统计检查 | Python/R 运行、失败记录、独立参考核对 |
| 图表 | Nature figure | academic-figure-prompt 概念结构 | 从结果生成的图与图注；必要时 Mermaid 示意图 |
| 写作材料与审稿 | [项目论文指南](../.agents/skills/epistat-research/references/manuscript.md) | 对照证据、论证结构与报告规范 | 可交接材料及回稿问题依据，稿件由用户自行处理 |
| 审阅 | 对应问题的 Nature 引用/统计/审稿方法 | Supervisor 投稿完整性 | 与位置和证据关联的问题、修订和未解决项 |

原有三个条件调用解决具体任务：`structured-comparison` 使用 Deep 比较有限对象并保留未知值；`sample-measurement-audit` 使用 Paper-WorkFlow 四模板与测量指南审计样本、合并、测量和估计目标；`reliability-benchmark` 使用 Supervisor 框架定义对照、指标和失效边界。原生入口的 `references/stage_routes.md` 列出原有来源用途，`references/eight_capabilities.md` 补充本次八能力映射和新增来源。

图示八项能力使用 `config/research_capabilities.json` 和 `scripts/research_capabilities.py` 映射到上述阶段。新增条件 `citation-api-audit`、`critical-appraisal`、`data-quality`、`notebook-audit`、`citation-formatting` 各补充明确缺口；它们不会让每项任务同时加载全部方法。Pandoc 与 CSL 的独立工具清单见 `config/research_tools.json`。

## 执行适配

| 上游执行方式 | 本项目执行方式 |
| --- | --- |
| 外部模型调用、固定模型设置 | 当前 Codex 推理，保留现有模型设置 |
| 审稿 MCP、Oracle | 当前 Codex 子代理；同模型家族独立上下文审阅仍标 provisional |
| Exa/Gemini 等检索服务 | Codex 网页检索、本地证据索引、公开 PubMed/Crossref 数据 |
| 图片生成 API | 概念图 Mermaid/SVG；定量图 Python/R |
| pw.py、StatsPAI、Web 平台、更新器、hooks | epistat CLI、研究配置、模板和本地文件 |
| 上游全局路径 | 本项目 `studies/<study>/` 和项目环境 |

保留的原文不修改，SHA-256 仍与固定上游相同；执行规则在 `.agents/skills/epistat-research/` 与配置中适配。PaperSpine 仅选纯文本论证/证据/审计资料，ARIS 保留规划、实验审计与共享文本，Nature 保留选定方法、共享写作规范和本地图形检查工具。闲置前后端、外部服务客户端、全局安装配置、重复技能镜像与大资产已移出项目副本。

“API”不作为删除关键词：Matplotlib API 参考有绘图用途，公开 NHANES、PubMed、Crossref 获取接口有资料用途，均保留。原 Nature 第三方图形预览资产未复用，来源说明保留。全局个人技能库没有修改。

## 使用与恢复

在项目根目录运行：

```powershell
.\.venv\Scripts\python.exe scripts\research_skills.py list
.\.venv\Scripts\python.exe scripts\research_skills.py doctor --deep
.\.venv\Scripts\python.exe scripts\research_skills.py restore
.\.venv\Scripts\python.exe scripts\research_skills.py route --stage writing --study survey_missingness
.\.venv\Scripts\python.exe scripts\research_skills.py route --stage literature --study survey_missingness --with structured-comparison
.\.venv\Scripts\python.exe scripts\research_skills.py route --stage protocol --study survey_missingness --with sample-measurement-audit --with reliability-benchmark
```

支持 `idea`、`literature`、`protocol`、`experiment`、`figures`、`writing`、`review`。`--with` 只能选择该阶段注册的条件。包保存选定来源、角色、适配规则、配置和研究输入指纹。**包是计划，执行状态为 planned；导出包不等于完成研究。** 在 Codex 中直接要求“按项目技能推进该阶段”即可，Codex 读取所需原文、执行任务、产出结果并记录实际用途。

实际使用记录包括源文件及固定 commit、读源与输入/输出 SHA-256、操作、验证、适配与未解决证据。本次实质应用见研究的 `protocol/skill_method_audit.md` 和 `protocol/skill_usage.json`：对 NHANES 唯一编号合并、BMI/SBP 缺失、测量及分析域进行了审计，并对三个研究问题作结构化比较；不是另一次正式研究或创新批准。

`third_party/research-skills/*.receipt.json` 记录保留文件。`.archives/*.curated.zip` 是确定性恢复 ZIP，逐文件与 ZIP 都有校验值。`restore` 保留已存在且验证通过的副本，拒绝覆盖篡改或未记录的文件；父库和固定 Gitlink 子组件分别校验。仅来源记录的重复库不自动恢复。

精选 ZIP 缺失时，恢复器可按原始 commit 和 ZIP SHA 获取上游归档，只重建 receipt 中的保留文件，不会重新安装完整平台。源码与恢复 ZIP 不纳入 Git；迁移可复制精选 ZIP 以离线恢复。下载失败明确报错。文件引用、内部别名与中文长路径由恢复器处理。

`scripts/research_skills.py curate` 依据 `keep_globs` 整批预检、准备精选恢复 ZIP、再替换清单所属副本；只有全部原文件校验通过才进行删减。范围严格限于源码库，研究数据、输出及个人技能不参与。精简前的清单、指纹和验收记录在 `tests/evidence/research_skills_history/` 保存，删除完整本地归档不删除固定上游的来源记录。

完整验证运行 `.\.venv\Scripts\python.exe scripts\validate_research_skills.py`，检查指纹、恢复保护、项目测试、环境与研究来源，并生成七个阶段的默认包，再逐项遍历配置中的可选条件生成工作包。当前与历史实测记录见 [验收](research_skills_validation.md)。

## 科学边界

保留已核对的抽样权重、有限总体真值、survey 设计方差、MI 参数/方差合并和有限自由度。通用独立观察、经济学 IPTW、ML 三种子或默认因果模板需按本研究改造，不能替代设计与 MCSE。新估计目标需要实现及独立验证。

学习优秀论文的结构和设计，再用自己的证据验证有意义的有限延伸；使用 `templates/anchor_paper_matrix.csv`。更换数据或组合常用方法不能直接证明创新。引用按元数据核实、获取全文、阅读全文、局部论断支持分别记录；Deep 模板省略未知值的写法在此改为明确保留未知和影响。

模拟 smoke/demo 与 NHANES BMI–SBP 样例保持演示，真实关联不解释为因果。正式实验、全文阅读和创新证据仍有待完成；技能数量、工作包、文件校验和当前审计均不能替代科学审核。方案继续使用现有 `plan-review` 与 `--review` 机制。

## 来源与许可


下表记录原仓库及核实到的许可边界。具体固定版本及各子目录的许可，以清单和下载副本中的原始文件为准；混合库不能按根目录一个许可证概括所有内容。

| source-id | 原仓库 | 许可与集成说明 |
| --- | --- | --- |
| `academic-research` | [Imbad0202/academic-research-skills](https://github.com/Imbad0202/academic-research-skills) | CC BY-NC 4.0；仅保留版本、许可和来源记录；方法通过 Codex 适配版借鉴 |
| `academic-research-codex` | [Imbad0202/academic-research-skills-codex](https://github.com/Imbad0202/academic-research-skills-codex) | CC BY-NC 4.0；精选方法、共享契约与实验支持文本，避免与原版同时注册同名入口 |
| `aris` | [wanshuiyin/Auto-claude-code-research-in-sleep](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep) | MIT；已有 Codex 原生技能镜像与适配说明，独立 ARIS-Code CLI 属于另一运行组件 |
| `supervisor` | [HKUSTDial/Supervisor-Skills](https://github.com/HKUSTDial/Supervisor-Skills) | 根目录 CC BY-NC-SA 4.0，部分技能独立许可；如 idea-evaluator 声明 CC BY 4.0 |
| `paperspine` | [WUBING2023/PaperSpine](https://github.com/WUBING2023/PaperSpine) | MIT；当前 PaperSpine5 仅参考证据、写作与图表方法，不直接执行产品入口 |
| `scientific-agent` | [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | 根 LICENSE.md 为 MIT；优先选择实验设计、统计报告与科学写作材料，运行依赖按具体技能检查 |
| `auto-empirical` | [brycewang-stanford/Auto-Empirical-Research-Skills](https://github.com/brycewang-stanford/Auto-Empirical-Research-Skills) | 根 CC BY-SA 4.0；合集包含 MIT、GPL、非商业及未知许可，保留 `docs/LICENSE_AUDIT.md` 与各来源说明 |
| `auto-empirical-paper-workflow` | [brycewang-stanford/Paper-WorkFlow](https://github.com/brycewang-stanford/Paper-WorkFlow/tree/2b9ad644554f4e38c0ea4af030e3a6e6f65658b9) | MIT；按上行父库的 Gitlink 固定版本补全，保留四份审计模板、测量指南及许可；由 Codex 应用，无需其平台 |
| `academic-figure` | [LigphiDonk/academic-figure-generator](https://github.com/LigphiDonk/academic-figure-generator) | MIT；选用独立 academic-figure-prompt 技能，完整 Web 平台未部署 |
| `nature` | [Yuan1z0825/nature-skills](https://github.com/Yuan1z0825/nature-skills) | 根 Apache-2.0；nature-literature-pipeline 另声明 MIT，图形第三方资产存在未明确授权的内容 |
| `paper-writing` | [Master-cai/Research-Paper-Writing-Skills](https://github.com/Master-cai/Research-Paper-Writing-Skills) | MIT；保留其对 [pengsida/learning_research](https://github.com/pengsida/learning_research) 的来源归属，借鉴论证组织，不替代医学方法规范 |
| `deep-research` | [Weizhena/Deep-Research-skills](https://github.com/Weizhena/deep-research-skills) | MIT；标题与截图吻合的候选，截图无法唯一确认身份；不执行其全局配置安装器 |
| `ccfa` | [mikubaka88/CCFA-Skills](https://github.com/mikubaka88/CCFA-Skills) | MIT，保留 LICENSE 与原文指纹 |
| `clarify-idea` | [cpt13-g/clarify-research-idea](https://github.com/cpt13-g/clarify-research-idea) | 当前公开页面及技能文件未找到显式许可证；保留来源，不能把公开可读等同于已明确授予再分发许可 |
| `openai-notebooks` | [openai/skills](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431/skills/.curated/jupyter-notebook) | 本技能 LICENSE.txt 为 Apache-2.0；完整模板、helper 与必要参考共 12 文件，安装在项目目录，由原生入口引用 |

Nature 的 `skills/nature-figure/assets/figures4papers/THIRD_PARTY_NOTICES.md` 必须保留。该说明明确指出上游参考脚本和预览图没有已知显式许可，不应认为仓库根许可覆盖这些资产；项目不得直接复用这些材料制作并发布论文图。图形参考可用于理解图表要回答的问题，实际图形由本研究数据和独立代码重新生成。[原第三方说明](https://github.com/Yuan1z0825/nature-skills/blob/7d5f160ebfe8033375b4afef7c5911aa4203c983/skills/nature-figure/assets/figures4papers/THIRD_PARTY_NOTICES.md)



## 选题、创新与质量的执行接口

能力目录新增 idea-development、innovation-audit、paper-quality，分别复用 idea/idea/review 阶段。
`scripts/research_capabilities.py route` 将本地行为规则和空模板的实际SHA写入planned/UNVERIFIED工作包。
`check --capability <id> --input <artifact_json>` 只核对已填结构和本地证据文件/SHA/位置是否存在；它不阅读全文、不检查位置的语义、不作独立审查、不提升科学状态。
实际工作规则见 `.agents/skills/epistat-research/references/research_quality.md`。

`scripts/evidence_snapshot.py create --study <id> --selection <json>` 将显式选定的非受试者证据复制到内容寻址的 `workflow/evidence_snapshots/`。
选择JSON包含 `selections` 数组，各行包含study-relative `path`、预期 `sha256`、`evidence_role` 和可核查 `location`。
`validate --study <id> --snapshot <study_relative_receipt>` 核验快照和每个副本并返回现有任务spec可用的 `inputs`（receipt与固定副本路径）。
新任务使用这些路径而非knowledge/latest.json、attachments.json或运行中ledger；无需迁移旧ledger，也不把旧任务状态重新标为accepted。
源材料后续变化不改写旧快照；更新研究证据应生成新快照并明确新任务/代码/方案绑定。快照可复核，不代表材料正确或科学审核通过。
