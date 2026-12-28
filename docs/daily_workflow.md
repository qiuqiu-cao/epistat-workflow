# 日常工作入口

干实验默认由 Codex [持续推进、独立复核并复跑](dry_experiments.md)，日常使用直接说研究目标或「继续这个干实验」即可。

项目根目录在 Windows 下可使用 `./scripts/run.cmd`（在 CMD 与 PowerShell 默认受限执行策略下均可直接运行）或 `powershell -ExecutionPolicy Bypass -File scripts/run.ps1`，自动调用项目 `.venv`，无需激活环境，也不改系统 PATH。脚本从其他工作目录调用时，仍在项目根目录执行；相对输入路径按项目根目录解释。它保留底层命令的退出码。没有参数时默认 `status`。各项目技能与双轨运行模式（轻探索 vs 正式封板）分工见 [docs/skill_modes_guide.md](skill_modes_guide.md)。提示：在 PowerShell 中传递含嵌套双引号的复杂 PubMed 布尔检索式时，优先直接调用 `.\.venv\Scripts\python.exe -m epistat ...` 以避免 `cmd.exe` 二次拆分引号。

| 目的 | 命令 | 影响 |
| --- | --- | --- |
| 定位干实验待办 | `./scripts/run.cmd status <study> --research` | 只读回查本地证据。省略研究名可看项目总览 |
| 论文策划、审查及降低 AI 起草量 | `./scripts/run.cmd manuscript workshop <study> --design survey --draft manuscript/paper.md` | [作者主导的论文审阅](paper_workshop.md)。无稿可省略 `--draft`，按设计换用适合的参数。 |
| 整理写作材料 | `./scripts/run.cmd manuscript evidence <study>` | 仅汇总已复核的干实验。正式材料与研究审批分开处理。正文由用户用 Gemini 撰写 |
| 核查回稿 | `./scripts/run.cmd manuscript evidence <study> --draft 回稿.md --against 原稿.md --design survey` | 追溯数字与引用，检查人群、单位和结论变化。没有原稿就省略 `--against`，参见[论文指南](../.agents/skills/epistat-research/references/manuscript.md) |
| 诊断现有中英文稿 | `./scripts/run.cmd manuscript diagnose 稿件.md --design observational` | 只读，给出按行定位的首句提纲和修订建议。有可比稿件时加 `--against 原稿.md` 比对数字和引文 |
| 编排待审正文 | `./scripts/run.cmd manuscript prepare <study> --design survey --bindings manuscript/bindings.json --primary slope lower upper --write` | 以 manuscript/paper.md 为源，在研究的 workflow/manuscript/ 生成待审稿、证据索引、反读建议及未签名清单。不加 --write 只预览 |
| 逐条核查论文论断 | `./scripts/run.cmd claim-check --source <来源.json> --claim "<原句>"`；完成独立审阅后用同一命令追加 `--review <意见.json>` | 记录可读范围，校验来源和引文，返回带定位的判定及改写。[操作示例与盲审记录](../workflow/tasks/claim-evidence-blind-lab/README.md) |
| 复杂抽样亚总体估计 | `./scripts/run.cmd domain-estimate --data <全框.csv> --spec <规格.json>` | 给出加权均值或比例、设计标准误、自由度和区间。[实跑示例与独立 R 复算](../workflow/tasks/subpopulation-analysis-blind-lab/README.md) |
| 项目和研究概览 | `./scripts/run.cmd`（或 `powershell -ExecutionPolicy Bypass -File scripts/run.ps1`） | 只读项目账本与 `studies/`；不生成快照 |
| 一项研究的全部记录 | `./scripts/run.cmd status survey_missingness --json` | 只读；含全部未验收任务与已记录门槛 |
| 思考期一键防撞车快查（Mode 1） | `./scripts/run.cmd radar quick --query "<3-6个去病种英文词>" --as-of YYYY-MM-DD` | 默认快查 7 个公开渠道（可加 `--doi` 滚雪球），直接输出精简 Markdown 撞车速报，默认不落盘留垃圾 |
| 选题前全景与防撞车扫描（Mode 2 立项） | `./scripts/run.cmd radar scan --query "..." --as-of YYYY-MM-DD --output studies/<study>/literature/<scan>` | 查 PubMed/OpenAlex/arXiv/ClinicalTrials/OSF/NIH RePORTER/GitHub/R-universe，落盘原始响应与 SHA-256 |
| 锚点论文前向引文滚雪球 | `./scripts/run.cmd radar snowball --doi "<doi>" --as-of YYYY-MM-DD --output studies/<study>/literature/<snowball>` | 经 OpenAlex 抓最新施引与相关文献，防换术语漏查 |
| 5 角度对抗查重计划 | `./scripts/run.cmd radar query-plan --query "..." --as-of YYYY-MM-DD --output studies/<study>/literature/<plan>` | 剥离中英文病种/数据集生成跨领域与在研查重计划 |
| 候选分面冲突与近邻去重 | `./scripts/run.cmd radar check-overlap --candidates <pool.json> --scan <scan_dir> --semantic --output <dir>` | 本地离线词法/分面/校准后 E5 冲突审计，默认不加载其他课题，指定 `--compare-study <研究名>` 才查该题公开范围外的本地重合 |
| 建立新题 | `.\.venv\Scripts\python.exe -m epistat new-study <study>` | 默认通用课题，有限总体示例须显式加 `--kind simulation` |
| 研究专属 PubMed 文献检索 | `.\.venv\Scripts\python.exe -m epistat literature <study> --query "<expr>" --as-of YYYY-MM-DD` | 检索式只含可公开内容，可重复指定。检查截断、失败、全文身份和发表警报，再读原文核对主张 |
| R、Python 实际可用性 | `./scripts/run.cmd doctor` | 探测核心包；显示 R 来源和绝对路径 |
| 锁定版本是否匹配 | `./.venv/Scripts/python.exe scripts/health_current.py` | 全部 Python 锁定包及五个 R 包；不重新安装 |
| 可选文档、检索工具实际探测 | `./scripts/run.cmd doctor --all` | 使用独立工具环境；不升级或安装 |
| 可选工具登记路径检查 | `./.venv/Scripts/python.exe scripts/health_current.py --all` | 查当前 `config/tool_runtime.json` 与知识环境路径；不代表实际检索、导出通过 |
| 项目任务详情 | `./scripts/run.cmd task status project` | 仅读取项目账本快照，不建锁、不刷新输入或更新状态 |
| 研究任务详情 | `./scripts/run.cmd task status survey_missingness` | 保留现有研究配置校验和账本刷新行为 |
| 历史恢复问题追踪 | `./.venv/Scripts/python.exe scripts/health_current.py --legacy-audit` | 专用于 2026-11-01 的固定快照；不作为日常环境门槛 |

`status` 不要求研究具有 v1 模拟配置，能够列出尚在选题或方案阶段的独立目录。它展示的是账本记录，未重新计算输入输出哈希，也未向原生代理查询存活状态。`accepted` 只表示记录中的任务验收，`running` 只表示记录中的运行状态；协调者必须查询实际代理后才能登记中断和恢复。概览最多展示每个范围的五项待办，`--json` 提供完整列表。目录外独立资料不会自动注册为研究。

机器问题和科研问题分别处理。R 路径失效、必需包缺失、版本不符、探测失败应修复环境；任务 `stale` 要先检查实际变更和依赖。`method_gate*.json` 中的阻断单独列出；即使某个文件写着允许，也仍需原有正式方案审核及当前配置、源码和证据校验。概览不会选取最新门槛文件来覆盖其他结论，更不会自动通过科学审查。

R 的启动、安装恢复与健康检查使用同一查找实现。现有 `D:/R/bin/Rscript.exe` 可直接使用；需要指定其他安装时，通过 `EPISTAT_RSCRIPT` 或研究配置 `runtime.rscript` 指定，安装恢复另支持 `--rscript`。显式配置的无效路径会报错，不会悄悄改用另一份 R。包仍进入项目 `.r-library`。确实缺环境时再执行 `python scripts/bootstrap.py --restore`；该命令先确认 R 路径，再进行 Python/R 依赖恢复。

工作按“确定当前任务 → 读取对应技能和证据 → 派发或执行 → 独立审查 → 提升当前最佳产物”推进。无需为查看状态创建新的阶段包，也无需每次运行全套测试。涉及统计核心修改时才执行相关单元测试和独立 R 参考；编排修改检查参数、路径、退出码、任务边界和失败处理。研究正式门槛与这些工程检查互不替代。

历史运行和正式审查按原指纹保留。本次编排源码更新会改变源码指纹，因此不能用当前源码强行恢复旧运行；使用原运行快照核对，必要时新建独立运行。清理仍通过 `scripts/storage_cleanup.py` 先预览，不因本入口的状态显示自动删除任何材料。
