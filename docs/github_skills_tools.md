# GitHub 技能与工具：八项能力的项目入口

本次补强已选择并下载固定版本的方法资料与本地工具，完成实际工具试用和独立审查。八项能力共用项目原生 `epistat-research` 入口；Codex 完成研究判断与写作，Python 编排、R 执行统计推断。下表区分已有研究能力、本次增补和实际验证，不把路由计划当作研究完成。

## 能力与实际作用

| 能力 | 方法与执行入口 | 本次状态与作用 |
|---|---|---|
| 文献检索 | ARS Codex/Nature；新增 K-Dense citation-management 的公开接口契约与项目 `epistat.pubmed_batch` | 真实查询 34 命中，15条/页，3页＋1次 EFetch，取回34条、无缺失/重复；原响应与对账保留 |
| 文献总结 | 已有 ARS/Nature/Deep；条件补充 scientific-critical-thinking | 新资料用于此次独立可靠性审查；没有新做全文综述，阅读范围和支持状态仍须逐篇登记 |
| 方案设计 | 已有 experimental-design/statistical-power；按需 Paper-WorkFlow 样本/测量审计 | 沿用已发生实际作用的方案与分析域审计；本次仅验证路由，正式方案仍待审核 |
| 代码生成 | 当前 Codex＋既有 ARIS；新增 OpenAI Notebook 模板与 helper | 从现有 demo 生成3个诊断 Python cells，实际执行，核对3000条方法记录/600个场景重复/100个样本种子、唯一键与有限正 df |
| 实验执行 | 现有 `epistat simulate`，Python＋R survey/mice/mitools | 既有演示执行与恢复继续使用；本次未重跑正式统计实验，统计核心字节保持不变 |
| 结果分析 | 现有设计方差、MI、有限df与MC误差；新增 EDA 本地 CSV 诊断 | 对同一 demo CSV 的24个字段、3000行做有界缺失/类型/分布描述；无权描述不代替调查推断 |
| 写作 | 已有 Paper Writing/PaperSpine/Nature；激活 scientific-writing 本地检查器 | 真实登记记录通过；故意改错百分比分母时检测到 `PERCENT_DENOMINATOR_MISMATCH`，仍需逐数字/论断审阅 |
| 排版 | 新增本地 Pandoc＋3种 CSL；正文 Word/PPT沿用原导出审核 | 同一组6条已审核元数据生成 Vancouver/NLM、APA、GB/T 7714—2015 数字样式，身份保留；没有新签 Word/PPT视觉验收 |

离线引用试用还验证了标题缺失和非法年份会失败，7条输入中的重复文献去重后为6条。八项正/负例检查均通过。项目全套测试与新增适配器候选共 **557 passed in 13.99s**；候选经独立审查后原样提升。原核心、研究证据/导出记录和3份 NHANES 原件共16项指纹对比保持一致。证据在 `studies/survey_missingness/workflow/pilots/github-capabilities/`，其中 `system-checks/pytest_execution.json` 绑定命令、日志及测试源码，`protected_inputs.json` 绑定原件指纹。

## 选入项目的固定来源

| 来源 | 固定版本 | 本次保留与许可 |
|---|---|---|
| [K-Dense scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills/tree/92ace75ac21efe19a620434e0ca4e356081fe807) | `92ace75ac21efe19a620434e0ca4e356081fe807` | 在原科学方法库上新增 EDA、citation-management、scientific-critical-thinking，52个原文件643,989字节；MIT，原文/工具/参考/许可不改写 |
| [OpenAI Jupyter Notebook](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431/skills/.curated/jupyter-notebook) | `49f948faa9258a0c61caceaf225e179651397431` | 完整所选技能12文件30,864字节；技能 LICENSE.txt 为 Apache-2.0，模板/helper/参考随同保留 |
| [Pandoc Windows portable](https://github.com/jgm/pandoc/releases/tag/3.12) | `3.12`；tag commit `381230ee36d8fa871c28f8982e22579f1a8f723b` | 项目 `.tools/pandoc/3.12/`；官方ZIP 42,114,462字节，SHA-256 `2a77ebc2517d13e95056e76b1cd5b574cfe958ac61aa6058117d80c22ca19b79`；GPL-2.0-or-later |
| [Citation Style Language styles](https://github.com/citation-style-language/styles/tree/0151fd1ed467ec54f4f2554d68fce9ccc6ff0118) | `0151fd1ed467ec54f4f2554d68fce9ccc6ff0118` | 项目 `third_party/research-tools/csl/`，保存3份独立样式与README；CC-BY-SA 3.0，保留样式作者/贡献者和原归属 |

较大方法库已经在 `third_party/research-skills/`：ARS Codex约5.38MB，Nature约0.86MB，PaperSpine约0.80MB，scientific-agent约1.09MB。当前13份精选副本共904个唯一原文件、9,452,016字节，另1条原Claude ARS仅留来源记录。数量表示已保留资源，不表示904项已实用研究。恢复ZIP、下载记录、逐文件SHA和个别许可证在 `.archives/`、`*.receipt.json` 和 `config/research_skills.json`；原始URL、下载时间、格式及大小均保留。

未重复引入整套论文平台、额外模型或图片API。旧仓库名 `K-Dense-AI/scientific-skills` 和旧CSL文件名在这次核实中不可用，使用上表实际原件。筛选理由、重叠与未选入候选见 `docs/github_candidate_selection.md`；升级前审计和入口更新后的重新核对见 `docs/github_existing_usefulness.md`。

## 使用

在项目根目录，使用项目 `.venv` Python：

```powershell
.\.venv\Scripts\python.exe scripts\research_capabilities.py list
.\.venv\Scripts\python.exe scripts\research_capabilities.py route --capability result-analysis --study survey_missingness
.\.venv\Scripts\python.exe scripts\research_skills.py doctor --deep
```

能力ID为 `literature-search`、`literature-summary`、`protocol-design`、`code-generation`、`experiment-execution`、`result-analysis`、`writing`、`formatting`。路由导出源版本、输入指纹和条件辅助，保持 `planned`、`UNVERIFIED`；执行后在版本化任务记录登记真正读源、操作、输入输出SHA与证据缺口。

以下输出目录名必须新建；示例用 `new-*`，不能直接覆盖本次试用。下列 PubMed 命令是未执行的调用示例，不代表该示例查询已完成；前述34条来自 `pubmed/summary.json` 保存的实际检索式（包含 survey weights 的 OR 条件和2020–2026日期范围）：

```powershell
# 公开文献元数据：按实际研究改检索式，区分本次范围完成和全查询覆盖
.\.venv\Scripts\python.exe -m epistat.pubmed_batch --query '"multiple imputation"[Title/Abstract] AND "complex survey"[Title/Abstract]' --output studies/survey_missingness/workflow/pilots/new-pubmed --page-size 15 --max-records 1000

# 本地显式CSV：有界无权描述
.\.venv\Scripts\python.exe -m epistat.github_tools profile survey_missingness --input runs/20261007T195251704571_simulate_demo/report/replicate_results.csv --output workflow/pilots/new-profile

# 从完整的现有smoke/demo运行生成诊断Notebook
.\.venv\Scripts\python.exe -m epistat.github_tools notebook survey_missingness --run 20261007T195251704571_simulate_demo --output workflow/pilots/new-notebook

# 经独立内容审查的清单；style也可选 apa 或 gbt7714
.\.venv\Scripts\python.exe -m epistat.github_tools bibliography survey_missingness --input manuscript/export_manifest.json --style vancouver --output exports/new-references

# 重放真实demo的离线一致性、非法引用与重复条目检查
.\.venv\Scripts\python.exe -B scripts\validate_github_capabilities.py survey_missingness --run 20261007T195251704571_simulate_demo --references workflow/pilots/github-capabilities/references-vancouver/references.csl.json --output workflow/pilots/new-offline-checks
```

`bibliography` 保留原 `validate_manifest` 内容审核门禁；不完整/被改动的清单会被拒绝。工具执行前校验脚本、必要helper/资源、Pandoc程序和CSL字节。新输出不允许落入原始数据或run目录；固定工具子进程禁止写Python缓存。

`notebook` 的3个可信生成cells在项目解释器按顺序执行并保存输出；Jupyter内核/UI没有验收。Notebook生成后，该CSV变化时，重放保存的cells会因SHA-256不匹配而拒绝继续。Notebook没有重跑统计，也未创建替代数据。

## 安装与恢复

本次用官方 skill-installer 下载 OpenAI 所选技能到项目目录；不是全局技能安装。全部上游方法由唯一原生入口引用，不同时注册所有第三方SKILL。

```powershell
.\.venv\Scripts\python.exe scripts\research_skills.py restore
.\.venv\Scripts\python.exe scripts\setup_github_capabilities.py
```

技能恢复可用项目精选ZIP离线完成；本次新增取得过程另记录在receipt。安装脚本核对固定来源与文件、Git blob指纹、官方Pandoc ZIP与提取字节；重复运行保留已验证的方法来源，拒绝被修改或新增的未知源码。工具登记在 `config/research_tools.json`，不改系统PATH、全局Python或R设置。迁移须携带忽略于Git的源码/精选ZIP及工具ZIP，或按固定版本联网恢复；本地固定GitHub API快照位于 `workflow/github_upgrade_inputs/github_api/`。

## 仍需研究判断的边界

- PubMed有10000命中窗口，窗口外需细分查询；日志区分用户截断与API限制。本次有限查询未补齐旧检索的截断记录。总数不变且不产生重复的查询漂移无法检测；限速只覆盖本进程。失败保留原响应，返回incomplete，不用模拟元数据替代。
- 引用脚本的DOI核查只证明注册/可访问，不能证明全文论断或所有作者字段正确；本次只运行离线检查，原引用阅读与支持状态保持。
- critical-thinking的GRADE/ROB等框架须判断适用性，不能机械用于方法模拟。EDA不能从真实数据证明MAR，通用技能不能替代survey设计、MI方差、有限df或MC误差。
- 当前demo与工程验收不构成正式科研/创新或外部同行评议。此次没有新做全文总结、formal实验或论文Word/PPT视觉验收；期刊特殊排版要求仍需核实。

下载/可用、实际试用、独立试用审查和正式研究作用分别登记在 `docs/github_integration_validation.json`、`docs/github_adapter_review.json`、`docs/github_upgrade_acceptance.json`。最终工程验收不会提升研究证据状态。
