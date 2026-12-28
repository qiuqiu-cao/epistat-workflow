# 真实数据研究的选题、审批与数值交付

只从明确指定的普通研究恢复，沿用项目环境和课题隔离。轻量探索不建目录。实际研究禁止用工程测试、模拟回执或待审材料推断真实结论。Python 编排，R 负责推断。已有模拟入口和探索分析没有改变用途。

## 1　立项前先验证价值

按 [选题指南](idea_workflow.md) 使用原文、反例和最便宜的推导。先写观察单位、分母和抽取规则。区分完全由定义决定的答案与幅度仍有决策价值的情形。依据外部证据和实践代价说明多大的差异会改变行动。若无法确定界限，保留未知。先对照最强竞争解释和维持现状。候选可全部淘汰。重启暂缓项须有可改变判断的新证据，并交原复核者复查。

用 `scripts/run.cmd selection STUDY --sources protocol/sources.json` 对同一问题逐源执行现用的可行性检查。文件中 `proposal` 使用 topic-check 的问题与测量要求。`sources` 是数据源列表，每项给出研究内 CSV 路径 data、JSON 字典 dictionary、测量列映射 mapping、许可依据 license、version、coverage、measurement 和已核许可 permitted。映射只替换列名，不能删除设计和时间要求。前期先核对提供方文档，没有实际 CSV 时不得假称完成样本交集核查。若来源不足，换源或收窄目标。未调整效应或显著性不能用于筛题。

## 2　明确选题轮次和独立复核

新立项以[独立探索与比较](selection_competition.md)为准。用户已授权自主选题时，由协调者直接执行探索、冻结和独立复审。旧制 historical_only 不授权本引擎的新实证运行。只有本轮独立停止复核和最终选择同时成立，才继续核对来源与程序。

正式归档时，按原流程把实际候选和淘汰原因存入 `protocol/idea_cycles/NAME/initial_pool.json` 并冻结。使用 `scripts/research_skills.py route --stage idea --study STUDY --cycle NAME`，不得由目录日期猜测。后续正式记录为同目录 cycle_final.json，保留 v2 的全部约束。准备和校验入口见 [原指南](idea_workflow.md)。

拟推荐候选的 `contribution` 记录以下内容。由主智能体从已做的比较中整理，用户不必填写。

- kind 取 discovery、extension 或 validation。decision 是要改变的决定，alternative 是最强替代解释，prediction 和 counterprediction 是同一观测上的不同预测。derivation 记录最简推导和仍未知的部分。
- if_supported、if_opposite、if_near_zero、if_uncertain 记录四种结果的不同后果，precision_basis 记录精度需求的依据。already_answered 和 all_results_equivalent 使用真实布尔判断。未核清不能凭缺省获得资格。
- 验证研究补充 prior_dispute、independence_basis、added_information 和 independence_verified。新验证问题保留原候选与来源，按自身目标重新核查。禁止把原主张直接重叠改写成部分重叠以求通过。
- 轮次级 exploration 保留已用资源和上限。用整数 used 与 limit 按事先约定的同一计量单位记录已用量及上限。用 can_change_choice 与 basis 记录继续的价值。仍有可改变决定的资料时列 next_evidence 与 change_if_found。只有实际用尽预定资源时才记录 budget_exhausted 为真。

复核者先独立看原件，不先看推荐次序。之后以当前证据快照核对双方意见。`scripts/run.cmd selection STUDY --cycle NAME` 返回去除 independent_review 的轮次指纹 snapshot。独立复核者的研究内 JSON 使用该 snapshot、context=independent、reviewer 和按候选 ID 组织的 judgments。每条填写 decision（accept、revise、hold、reject 或 duplicate）、strongest_objection、value_basis、source_location、design_limits 和未解问题列表 unresolved。重评暂缓候选还须给出 reopen_condition、reopen_basis 和具体的新证据编号 reopen_evidence_id。将原有 independent_review 绑定到这份文件的相对路径和实际哈希，再运行检查。候选或证据变化需重新独立复核。

`eligible_for_comparison` 只表示单个候选具备比较条件。进入新立项还须 competition_status 为 reviewed，next_step 为 compare，且该题为 eligible 中的唯一选择。脚本只能检查输入、记录与部分矛盾。原文实质支持、样本独立、同义重复、跨轮次暂缓史及身份由协调者按原件核实。保留所有分歧，禁止依靠角色名称、分数、改题名或签字替代科学证据。

## 3　实证方案和具名审批

适用范围为普通研究、公开且允许科研使用的真实观测数据、已清洗的单一 CSV、使用项目 R 环境的两份独立实现和可精确比对的扁平数值结果。复杂抽样亚总体使用 survey_subpopulation，保留设计权重、层、PSU 和有限设计自由度。其他已验证的普通分析用 general。首期不支持自定义嵌套结果、未经验证的环境以及不能精确比较的多套输出。遇到超出范围的方案暂缓正式导出，不改成模拟研究绕过边界。

沿用 RawDownloadReceipt，原始文件置于 data/raw 并只读，字典存本题可复核文件。用 `source_chain.register(study, case, data, receipts=[...], transforms=[...])` 绑定下载回执、字典、转换脚本及分析表。禁止覆盖回执或未登记就把旧结果转为正式结果。

本题 `protocol/empirical.json` 使用以下字段。

| 用途 | 字段与要求 |
| --- | --- |
| 身份 | study 为目录名，kind 为 empirical，profile 为 formal，data_origin 为 public_observed。cycle 和 candidate 对应完整选题轮次与已核候选，case 对应来源登记。 |
| 文件 | data 为 data/processed 下的 CSV，code 与 reference_code 指向 analysis 下两份独立编写的 R 代码，family 指明分析类型。 |
| 设计与许可 | population、eligibility、estimand、chronology、comparison、outcome、bias、sampling、missingness、license、version。estimand 与已核候选一致。 |
| 推断与边界 | primary、sensitivity、uncertainty、failure_rule、scope、precision。说明何时失败、怎样报告负结果及不确定性。 |
| 输出 | fields 为字段名到含义和单位的映射。至少包含纳入数 n、来源分母 n_total、estimate、se、lower、upper。复杂抽样另含 design_df。声明全部附加数值字段。 |

两份 R 程序各自通过 commandArgs 读第一个参数的 CSV，输出第二个参数指定的 JSON。须通过原有负对照与健康检查。源数据核实、独立程序的实质差异和统计方法仍由复核者确认。

1. `scripts/run.cmd empirical inspect STUDY` 只读预检。材料不齐先修复。核对真实来源、设计与限制后运行 `scripts/run.cmd plan-review STUDY --empirical`。未变化时复用同一待审入口。显式新审使用 --new-review，旧记录留存并停止适用。
2. 实际具名审核者检查 `protocol/empirical_reviews/ID/review.json` 的绑定及每项检查，填写 reviewer、带时区的 reviewed_at、rationale、checks、findings、decision。未决意见留在原记录，修订后新审。模型不得代填或伪造。系统不能认证现实身份。
3. 仅对已获批 ID 运行 `scripts/run.cmd empirical run STUDY --review ID`。在返回的 workspace 内核清两组输入与账本，用 `scripts/run.cmd empirical finish STUDY --review ID` 连接原有 [finish 会话](dry_experiments.md)。独立复核者提交实际复核意见，主智能体处理会话请求。审批范围内的两组 R 共用本次输入快照，重审后保留旧运行及剩余次数。同一课题按默认上限八轮累计，单次取两组中已用尝试较多的一组，既有否决或用尽不得重置。中断后先用同一 ID 恢复。核查修复依据、剩余预算、失败和再次失败的动作。改变分析输入、程序或批准范围必须重新送审，不得通过新 ID 清空同题失败。
4. 仅双份 R 结果与独立复核均成立时执行 `scripts/run.cmd empirical export STUDY --review ID`，交付 `exports/empirical/ID/empirical.json`。使用前运行 `scripts/run.cmd empirical verify STUDY --review ID` 重查当前输入、审核、结果和导出。仅支持正式数值包。Word、PPT 和投稿另依文稿审核、证据和逐页验收，不得套用模拟报告的导出凭据。

## 4　云端恢复、交接及回稿

对已授权的云端交付，先在本次隔离目录准备且只放可交付文件。保留运行依赖、源文件与失败记录，按相对路径列 size 和 sha256。用已核定的独立目录生成 files 清单，可复用 `scripts/verify_recovery.py` 的 inventory。上传 ZIP 后记录提供方文件 ID、原始包 sha256 和 files，保存在包外受信清单。通过连接器按实际文件 ID 将云端文件读回独立位置。

用 `.venv/Scripts/python.exe scripts/verify_recovery.py READBACK.zip MANIFEST.json --file-id ID --sha256 SHA256` 核对下载件。工具在空临时目录逐件恢复比对，不自行访问云端、不清理用户资料。文件 ID 和指纹必须从实际上传及独立读回取得，不能用本机同一副本冒充。再核对课题、运行及依赖可用性后，仅清理已授权且属于本次的临时文件。失败时保留唯一证据。云端副本与项目内运行代码用途分开。

交接只提交可追溯的主张、字段、图表、引用位置及限制给作者。沿用用户自行使用 Gemini、GPT 核对返稿的分工。逐项检查主张、分母、时间、单位、统计不确定性、引用与期刊报告要求。记录实质修改的时间、理由、依赖和复审状态。待返稿时不声称论文完成，不代投稿。

## 5　用缺失回答检验决策能否翻转

这是独立的轻探索入口，不读取课题目录、不写审批。适用条件为两个互斥组、同一二元结局和同一观察窗、分母固定且各组未知结局可以自由变化。先依据问题说明差值界限。有经济或伦理取舍时保留外部依据，只有判断方向时才用零。未知回答与已知阴性必须分离。

以下人工构造示例仅演示调用。Windows 命令行可用 `scripts\run.cmd bounds < contrast.json`。PowerShell 用 `Get-Content -Raw -Encoding utf8 contrast.json | .\.venv\Scripts\python.exe -X utf8 -m epistat bounds`，非 ASCII 输入需确保管道为 UTF-8。

```json
{
  "unit": "counts", "disjoint": true, "source": "synthetic demonstration",
  "outcome": "binary status at the planned visit",
  "threshold": "0", "threshold_basis": "direction alone",
  "left": {"name": "A", "total": 10, "events": 4, "other": 5, "unknown": 1},
  "right": {"name": "B", "total": 10, "events": 3, "other": 5, "unknown": 2}
}
```

每组 total 必须等于 events、other、unknown 三项之和。填人数用 counts，已发布的整数加权总量用 published_mass。先核对原件，遇到表内舍入差异，保留原总数并另标明按分项合计的敏感性设定，禁止暗改余数。阈值为比例字符串，0.01 代表一个百分点。只判断左组减右组是否严格超过界限，恰等于界限归入 at_most。以精确分数判断，percentage_points 供阅读。

两组都将未知结局分配到相反极端，得到 minimum、maximum，分别保留各组新增事件量。它们是假设情形。若答案未确定，single_group_checks 表示在另一组未知结局仍任意变化时，只核清一组能否确定答案。above_if_at_least 和 above_if_at_most 分别表示新增事件量至少或至多多少就足以超过界限。at_most_if_at_most 和 at_most_if_at_least 给出足以判定未超过的相应条件。null 表示单凭这一组做不到。示例的范围为负 10 到正 20 个百分点。只核清 B 组时，若新增 0 则 A 比例更高，若新增 2 则 A 不会更高，若新增 1 仍须补证。

这不是置信区间、缺失机制检验、估计个体结果或政策效果。不能处理组间重叠、共同约束、全体未入样者及分母本身不清。不得从加权总量倒推样本人数或需要访谈的人数。抽样不确定性另依设计在 R 中评估。需要联合精度时不能将边际标准误当作独立信息。

## 6　证据重启与探索终点

检查外部文献中所有标为部分或高度重叠的来源，须同时列入候选依据并核对全文对应位置。只标记摘要无法获得资格。已有直接重叠仍须撤回原主张。初池暂缓题重新评估时，以证据号对应到原件，核对已有来源的 DOI、PMID、研究注册号、标题、网址和跨记录的标识关系。来自扫描的记录采用登记的原文指纹，避免把同一检索响应中的不同论文合并。手工单件采用单件快照。重排版、换链接、重复收录不能构成新证据。命中同名而实为不同工作的情况先查清出版记录。不同标识也不能证明人群独立。真正新增的测量或独立资料须由原复核者核对重启条件和科学意义。

仍有能改变选择的资料时，check_decisive_evidence 要求先核对它，不能把单个候选的局部资格当作本轮已选。初池已记录的 exploration.limit 必须沿用，used 不得回退，预算耗尽标志必须与实际用量一致。没有预设这两个字段的旧初池继续兼容，不能据此证明历史用量。若确定继续调查已无价值且有理由、当前无合格项，report_no_selection 允许本轮空选，保留所有未决理由。该状态只终止本轮，不清除争议，不代替学术审核。发现实质新路线时重新核对证据及原有预算。
