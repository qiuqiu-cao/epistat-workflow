# 按任务事实选择补充技能

项目仍按阶段选择一个主方法；辅助技能只针对独立缺口。顾问读取 `config/research_skill_advisor.json`，依据**当前 Codex 从实际任务判断并显式给出的事实**，建议适用于该阶段的本机技能。用户无需知道事实标签。没有相应事实就不推荐；没有推荐并不表示已经穷举全部技能或任务需求。

顾问仅检查所选技能 `SKILL.md` 的本地字节和登记 SHA-256，不执行技能、不联网、不读取研究数据、不上传文稿，不修改系统或全局技能。`available` 只代表文件与登记指纹一致；它不是已读、已用或质量验收。`missing`、`changed`、`unsafe_path` 明确显示不可用；当前 Codex 应报告缺口或记录适当的原生替代，不能悄悄当作已核实。登记文件后续发生变化时，应先检查新旧内容及相关项目规则，再审查更新登记指纹。

用户明确命名的技能按会话中的技能规则处理；顾问清单不穷尽这些技能，不能拦截或替代明确请求。技能中的第三方平台、额外模型 API、数据外传或自动发布要求，继续受用户与项目规则约束。

## 入口

```powershell
.\.venv\Scripts\python.exe scripts\research_skill_advisor.py list
.\.venv\Scripts\python.exe scripts\research_skill_advisor.py recommend --stage review --fact statistics_review --fact reporting_guidelines
.\.venv\Scripts\python.exe scripts\research_skills.py route --stage review --study epistat_ideas_20261107 --fact statistics_review --fact reporting_guidelines
```

第一条显示已登记的事实、适用阶段与用途；第二条只向终端输出计划；第三条把建议、原因、文件状态、登记和实际哈希、范围与拟产物加入现有阶段工作包。`--fact` 可重复；未知事实报错、在创建工作包前停止。事实正确但阶段不适用时明确给出零建议，不自动扩大范围。原来的不带 `--fact` 入口仍可用。

本机全局技能（默认 `skill_scope: "codex"`）从 `CODEX_HOME/skills` 读取（未设置时使用用户 `.codex/skills`）；项目内技能（显式标 `skill_scope: "project"`，如 `ppt-effects` 与 `academic-paper-craft`）直接从本仓库 `.agents/skills` 读取。所有注册项只允许 `<skill-id>/SKILL.md` 且解析后必须留在对应技能目录内。参考路径和哈希是固定文件身份，不会把用户给出的任意路径或文本当执行命令。

## 目前登记的任务事实

| 事实 | 适用任务 | 对应的真实产物或检查 |
|---|---|---|
| `citation_verification` | 核对文献身份和支持范围 | DOI/PMID、原文位置、论断支持与未知表 |
| `reporting_guidelines` | 检查适用报告规范 | 条目完成、部分完成和缺口表 |
| `statistics_review` | 核对医学统计数字 | 结果文件、分母、复算及差异记录 |
| `chinese_literature` | 需要中文文献 | 中文检索式、实际获取状态和可核查来源 |
| `journal_targeting` | 比较中文目标期刊 | 期刊范围、研究类型、核验日期与未知项 |
| `academic_polishing` | 需润色论文 | 不改变科学含义的修订稿及修改记录 |
| `table_formatting` | 检查或规范论文表格 | 表格源值、表注、分母和格式核对 |
| `publication_figures` | 制作发表用图 | 实际数据、绘图代码、图例与视觉检查 |
| `notebook` | 明确需要Notebook | 记录数据/环境并验证实际运行的Notebook |
| `citation_formatting` | 规范引用格式 | 按目标样式的格式及顺序核查 |
| `claim_verification` | 核查具体论断 | 来源位置、支持范围和未解决项 |
| `submission_checklist` | 准备投稿材料 | 逐项状态及未解决问题；不自动投稿 |
| `academic_presentation` | 制作学术汇报 PPT | 基于审查清单导出学术导航/动效 PPTX 与逐页 PNG（项目级 `ppt-effects`） |
| `peer_review_rebuttal` | 论文去 AI 味精修、基金文本打磨与同行评审逐条返修 | 去 AI 味修订稿、原子化审稿意见策略表与证据绑定逐条回复（项目级 `academic-paper-craft`） |

`claim_verification` 的 `citation-check-skill` 仅借鉴逐项核验结构，项目规则优先：**日期未知保持未知，不猜最近年份；不机械采用统一±10%约数阈值；合理四舍五入和等值单位换算按精度及原文语境核对，不一律判错**。来源冲突需核对适用范围及原文，不仅凭较新解决。引用身份、网络检索命中或格式正确不能自动认定论断受支持。该适配不修改用户的全局技能文件。

每项登记还有具体适用阶段、去重原则和边界；本表不代替阅读选中的真实技能。当前入口仅覆盖列明的辅助需求，不是对所有安装技能的自动分类。遇到未登记但任务适用的技能，当前 Codex 仍可按会话规则直接使用，并记录实际读源与用途。

## 路由与执行的区别

阶段路由现在对 `protocol/initial_pool.json`、`protocol/completed_cycle.json`、`protocol/skill_usage.json` 和 `literature/evidence_registry.json` 进行显式输入指纹登记（文件存在时）。不会用宽泛 `protocol/*.json` 自动纳入任意文件，也不纳入原始受试者数据、任务账本或可变的 `workflow/latest.json`。指纹表明字节身份，不能证明论断正确。

阶段包写入前会检查研究目录、`workflow/skills` 和输出路径的符号链接、Windows junction 和解析边界，拒绝被重定向的目录以及已存在的目标包，不覆盖既有内容。检查围绕逐级创建及文件创建重复执行，保护普通操作和已有链接；它不提供对另一进程同时恶意替换目录的原子防护。Windows 真实链接测试依赖建立符号链接/junction的权限，无法建立时会标为跳过而不是声称已验证。

真实任务仍由 Codex 读取适用方法并完成研究，将实际读源、操作、输入输出 SHA、结果和缺口登记在任务账本或研究的 `protocol/skill_usage.json`；独立上下文审查及正式 `plan-review` 仍按项目现有流程。`planned`、`UNVERIFIED`、`not_asserted` 在顾问和工作包中不会自动升级。

现有阶段路由历史上按时间戳生成包，旧包可能是任务的真实审查依据；本次没有改写或删除它们。新增顾问自身默认只读且不落盘。今后可编辑成果按用户当前单一最佳版本规则维护；只清理没有当前依赖的可替代产物，原始数据、审查依据、运行身份和仍被引用的输入保留。
