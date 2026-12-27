# GitHub 增补前的技能与工具实际效用审计

日期：2026-10-08（Asia/Shanghai）。执行者：`/root/usefulness_audit`。范围：本地只读审计、指纹核对和可执行试用设计；未联网、下载、安装、跑研究、改源码、改原数据或提升任何研究证据状态。正式科学批准、创新和全文阅读状态不受本任务影响。

## 结论与基线

项目已经有八类能力的大部分骨架。最有价值的下一步是补检索完整性、激活已有离线一致性检查器、接入可切换引用样式，并对新增方法做有限且可核对的试用。没有必要每类再引入一个独立平台。

不可变基线 `workflow/github_upgrade_inputs/manifest.json` 的六份快照 SHA-256 本次全部匹配。基线记录十三条来源，十二份精选资源，一条原 Claude ARS 来源记录。840 个保留文件和 17,969,503 字节是历史精选记录的数值，不能等同于 840 个已使用能力。本次还核对了历史 `protocol/skill_usage.json` 所记录八份实际使用源文的现有 SHA，全部匹配；这支持历史记录的完整性，不代表本审计再次执行了那些方法。

最清楚的实际方法效用是 Paper-WorkFlow 五份样本/测量/设计材料和 Deep 三份结构化比较材料：历史审计重算了 SEQN 合并、样本域及读数次数，发现 BMI 插补实际针对 SBP 可观测成年域中的 52 人，而 159 名 SBP 缺失成年人不在分析域；比较三候选问题时保留了实施和创新未知项。证据见 `studies/survey_missingness/protocol/skill_method_audit.md` 及 `skill_usage.json::sources/read_only_recalculations/candidate_comparison`。本次没有重读 XPT 或重算统计估计。

八类能力共用当前 Codex、项目 Python/R、持久任务交接和证据约束；不应把图中的八个框解释为必须安装八套生成系统。

## 八类能力：已起作用、最小补充与可核对试用

以下试用均为建议，**尚未由本审计运行**。实际执行由集成任务在独立研究/attempt 中完成并登记读源、输入、操作、输出、SHA 和缺口。命令前缀统一为 `.\.venv\Scripts\python.exe`。

| 用户图中能力 | 已有实现与具体作用 | 当前边界、最小补充 | 可核对产物及有限 pilot |
|---|---|---|---|
| 文献检索 | PubMed 文章自身 DOI/PMID/PMCID 解析、Crossref 题名匹配、PMC XML 下载及 BibTeX/RIS；记录检索式和失败，获取元数据不升级全文或支持状态 | 基线 `literature.py:66–155` 每查询只请求一次 esearch、`retmax=limit`，没有 `retstart`；两个近期查询为 44→15、19→15，均截断。优先修分页与日期/去重/失败日志；可补同一固定科学技能库的 PubMed 方法文本，实际脚本仍归项目维护 | 隔离 study 的检索日志、原始响应、去重元数据、RIS。先用假响应的三页、重复 PMID、第二页失败和命中数变化验证完整性；再以 `-m epistat literature github_skill_pilot --as-of 2026-10-08 --limit 15` 做有限公共检索。逐查询报告总命中/实际获取/失败/截断；不能以 limit≥当前命中数冒充通用分页验证 |
| 文献总结 | 离线 E5＋关键词混合检索提供原件位置；Deep 已实质帮助三问题字段比较。文献、草稿、结果和协议分开，避免草稿作为外部证据 | 当前 review matrix 为 37 条 metadata_verified、0 条 fulltext_read、7 条已有 claim_supported；读取矩阵不构成新核实。ARS/Nature/Deep 方法已有重叠，不再安装云 RAG 或第二套论文库 | 选一篇可读公共方法全文，形成目标参数/抽样/缺失/方差/df/限制六字段摘要，逐项绑定页或章节；摘要与全文交叉复核。运行 `-m epistat context github_skill_pilot 'sampling design missing covariates' --mode hybrid --limit 3` 检查返回原件位置；片段仅供定位，全文未获时交付带缺口的摘要，保留 fulltext_read=false |
| 方案设计 | 项目 route 能选 experimental-design/statistical-power 并提供输入指纹；Paper-WorkFlow design/sample/measurement 审计已明确目标域、真实关联与有限总体目标差别 | 正式计划 pending，不能把方法模板或工作包视为正式批准。通用功效/随机化示例与当前复杂抽样模拟的 ADEMP、MCSE、设计自由度不同，必须改造；暂不加第二个基准平台 | ADEMP 与“已实现/新增/不支持”映射、场景键清单及预算。用既有运行填一个有限方法比较说明和 MC 精度规划，明确每次总体的投影真值、PSU/层/权重/FPC/df/失败政策；运行 `scripts\research_skills.py route --stage protocol --study github_skill_pilot --with sample-measurement-audit` 只生成 planned 包；实质内容与正式审核仍单独记录 |
| 代码生成 | 当前 Codex 在项目内维护 Python 编排、R 引擎、明确方法失败记录、配置和代码快照；独立矩阵/PSU score/R 合并参考验证程序值 | 泛用 OLS、iid bootstrap、自动 IPTW/因果模板不能代替 survey；大型 Auto-Empirical R 技能默认经济学、M1→M6及 causal 方法，宜沿用输入输出契约，避免照抄估计器。没有必要下载另一套“自动统计代码”平台 | 每项新代码有小夹具、接口说明和独立数值参考。首个 pilot 为文献分页修复，运行 `-m pytest tests/test_literature.py -q` 及新增分页测试；不动统计核心。以后统计核心改动须相关测试＋`tests/reference_statistics.R` 参考，不能仅检查代码存在或能运行 |
| 实验执行 | smoke/demo＋不可变运行目录/checkpoint、拒绝不相容恢复、版本快照；历史验收有新 smoke 18 个检查点/90 条方法记录及恢复证据 | 这些是演示，不是 formal。逐方法 tryCatch 不能代表总体生成/缺失生成失败也已计入完整排定分母；新增统计方法、网格、全缺失 PSU 支持诊断需专门实现与核对 | 新建 `github_skill_pilot`，运行 `-m epistat simulate github_skill_pilot --profile smoke`，保存 run_id/配置/引擎/结果；再以 `--resume <本次run_id>` 验证检查点不变。对账排定、成功、失败、未完成的 scenario×replicate×method 键。formal 试用不在本集成验收范围 |
| 结果分析 | `reporting.py:26–51` 已算 bias/RMSE、成功覆盖、覆盖 MCSE/Wilson、失败率和全部已有记录覆盖；历史独立审查重建检查点到报告。R 引擎保留每次有限总体真值、survey subset、MI 参数/设计方差合并及有限 df 的 t 区间 | 缺配对方法差与 MCSE、插补支持/诊断和完整排定分母；结果图需实际文件，不可由 AI 编造。可补科学可视化/EDA 的明确缺口材料，但不引入通用 Python iid 推断作为核心 | 从本次 smoke 的实际 CSV 画带 MC 不确定性/失败分母的图，登记 run_id、字段、代码和图 SHA；复核一行 MCSE、一次失败的分母与来源。正式配对比较另建独立手算夹具，不以本次演示宣称优越性 |
| 写作 | 五角色闭环已有真实两轮返修，数字绑定和引用位置审查曾修复方法、测量、单位和范围描述。PaperSpine纯文本/Nature/paper-writing 分工足够 | 大型 scientific-agent 精选副本已有 scientific-writing 八个依赖-free、离线 CLI，但文件存在不证明项目已执行。优先激活 `check_consistency.py`、`check_references.py` 等。上游 human_verifier/submission_ready 不应改写为 Codex 的人工核验或正式批准 | 为一段方法/结果和一张表生成只读转换的 consistency/source manifest；运行两个 CLI 的真阳性及错误分母、重复 DOI 反例。输出检查 JSON、明确问题和修订段落；原证据状态不变。摘要仍最后重写，无实测结果不写结果段 |
| 排版 | 经内容审查的 manifest 导出 editable DOCX/RIS/PPT；`exports.py` 验证数字和引用绑定、content SHA，register_visual_review 要求全页及来源/输出 SHA。精确 export 已有 5 页 Word＋8 页 PPT 实际独立逐页验收 | 简单 `vancouver()` 为硬编码样式；没有通用目标期刊样式切换或 EndNote 活动字段。可补项目内 portable Pandoc/citeproc＋固定 CSL styles，沿用现有导出和视觉验收；不再安装重复 Office 平台或完整上游图片平台 | 用三条真实登记参考（有/无 DOI、期刊文章/官方资料）和 demo 文段生成 Vancouver/APA 两版，核对同一引用身份及排序；输出 DOCX/RIS及全部页面图，保留 metadata 缺字段。逐页目视后登记验收；citeproc/渲染成功不等于来源真实或期刊合规 |

## 必须修正的现状表述

1. 检索日志的三个 failure 都是 `operation=fulltext`，不是三个检索式失败；两个近期查询的截断是真实存在且已明确记录的覆盖缺口。现有经典模拟题名查询为零命中，种子 PMID 仍可获取；不能把此单次零命中解释为文献不存在。
2. 历史快照“最新视觉验收 pending”不适用于已验收的精确版本。`exports/2026-10-08T013539_0800-c9329a7d/export_record.json` 本次解析显示 status=accepted、visual_review=pass、issues=[]、docx=5、pptx=8，receipt SHA 为 `2af3333341e32285ca721953766e6b68b4172407dbc5f6b8fd52f9856ac50903`，与 `final_qc_independent_quality.md` 一致。本次读取了历史逐页验收说明，**没有重新打开页面，也没有签新的视觉验收**。
3. 469 passed in 13.10s 是 `tests/evidence/workbench_v3_pytest_result.txt` 的历史原始日志；本次新运行测试数为零。统计参考只验证限定夹具；MI 参考复用同种子的 mice 完成数据，并非独立插补算法；haven/pyreadstat 共享 ReadStat。
4. 工程审查或同模型家族新上下文审查可改善交接，不能冒充外部同行评议。source 下载、SHA 检查、route 包、检索成功、摘要生成和排版成功都不能自动升级 scientific_approval/novelty/fulltext_read/claim_supported。

## 应沿用与不应引入

- 沿用：单一 epistat-research 原生入口、固定版本精选库和 receipt/恢复 ZIP；ARS Codex 文献方法、Paper-WorkFlow有实际发现的审计模板、ARIS真实性检查、PaperSpine纯文本、Nature定量/写作规则，以及项目已验证的 survey/mice/mitools 核心。上游原文保留，执行适配在项目入口和配置完成。
- 激活已有材料：scientific-writing 的单位/分母/方法结果一致性和 DOI/PMID 去重 CLI。它们只读用户提供的明确文件，校验结构和语法；不联网核实引用，不能替代读源。
- 候选最小增补：同一科学技能库中的 PubMed 检索、有限文献总结和科学可视化/EDA条目；只有 GitHub筛选证明它们解决上述具体缺口、许可及本地依赖可接受后再保留。可切换样式的 Pandoc＋CSL 是与现有导出互补的工具候选。本审计只读了已保存的主源元数据（Pandoc tag 3.12、CSL commit 0151fd1ed467ec54f4f2554d68fce9ccc6ff0118），不把它们当作已下载安装或最新安全性证明。
- 不引入：付费或外部模型/图片 API、云论文 RAG、MCP/Oracle模型审稿、后台常驻 Agent、上游完整平台/全局安装器/更新器、原 Claude ARS重复注册、第二套任务账本或知识服务。无明确许可材料不得按“GitHub可读”默认为可再分发；混合库按实际保留目录核对许可，不默认根许可覆盖所有资产。
- 大型 skills 必须放在本项目 third_party 下并有固定来源、许可、下载记录、逐文件 SHA及可恢复归档；按阶段只加载有关条目。大小与数量不作为科学效用指标；每项新增都要映射到一个真实产物、一项可验证变化和一个未解决边界。

## 交付验收要求

集成报告对每项候选分开列出 `available`、`downloaded_and_verified`、`pilot_executed`、`pilot_reviewed` 和 `research_effect`。至少保留一次成功路径和一次有解释的缺口/拒绝路径；使用公开数据或明确离线夹具。任何试用失败如实登记，不用模拟结果替换失败公共下载。现有原数据、正式协议、文献阅读/支持状态、统计依赖和全局个人技能应保持原始指纹。

试用级效用的可接受结论是“完整取回这次有限查询”“检查器抓到这次单位或分母错误”“样式切换保持引用身份”“新图可追溯到实际结果”。不能由此宣称系统综述完整、全文均已读、统计方法通用有效或论文可发表。

本审计输入/读源与 SHA、操作、输出和缺口在同目录 `execution.json`；提交在 `submission.json`。账本身份 `/root/usefulness_audit`，由不同身份审查并由协调者提升规范产物。


## 入口更新后的重新核对（协调者第二次尝试）

执行者 `/root`。原尝试因项目技能入口新增八能力段落而自动失效；保留原尝试，不继续使用原验收。以上原报告作为明确的升级前审计保留，其“尚未试用”及历史数量只描述当时基线。此次重新读取原审计报告、当前原生技能入口、八能力清单及实际试用记录，核对变更对原结论的影响。

八项能力仍映射到原有七阶段，保持一个主用方法与条件辅助，没有新增全局模型或平台。入口明确区分 planned 工作包和实际执行。当前新增的 EDA、引用管理、批判性审查与 Notebook 因各有互补用途而保留；原统计核心和正式审核接口未改变。

此次公开 PubMed 试用总命中34，按15条分页，实际3页取回34条元数据、1次EFetch，完整覆盖该有限查询。结果与失败对账、原始响应和SHA均保存；只证明本次有限查询完成，未证明系统综述或创新。Notebook核对了已有demo的3000条方法记录、600个场景重复、100个样本种子；这些并非3000份独立样本。三种CSL转换保留同一组6个引用身份，缺字段仍缺失。离线一致性/BibTeX试用8项检查通过，包括故意错误的分母、标题/年份和去重。

方案设计、实验执行、全文总结与正式写作的研究作用仍以原有实用记录及后续实际研究为准，不把本次8个route包作为新研究完成。今回没有新做全文摘要、正式实验或Word/PPT视觉验收。以上记录不升级全文阅读、论断支持、创新或正式研究状态。

第二次尝试指纹、实际操作与缺口见本次execution.json。canonical入口在最终验收前若继续变更，须再次失效核对。
