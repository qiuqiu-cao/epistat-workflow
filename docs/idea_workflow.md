# 科研选题与防撞车工作流

新题的 `radar quick`、`scan` 和 `check-overlap` 默认不读取其他课题。`--sources all` 指全部公开渠道。需要核对某项旧研究的重合时，加 `--compare-study <研究名>`，可重复点名。内部材料留在本地，只供查重。检查重合时会忽略历史扫描中的内部条目，重新核对指定课题的当前方案。导出元数据时默认只列外部来源。若再次点名，只有本轮指定且仍与原件一致的内部记录可单列，不自动获得论断支持。未查内部记录时保留该项覆盖缺口。

需要对多个真实数据源做同题比较、导出已核实证数值或检查重启条件时，按[真实数据研究的选题与审批](empirical.md)操作。新入口 `selection` 只生成下一步建议，不改变历史选题、审核或实验状态。

## 模式 1 · 轻探索

有明确选题就直接判断，开放选题再比较不同机制。优先说明谁需要做什么决定、最有力的反例，以及哪个最小验证能改变判断。证据不足时说清缺口。能从已有材料解决的分歧直接处理。候选数量、讨论轮数和追问均随需要调整，可选用[思考卡](../templates/idea_card.md)。无需建研究目录。

从[选题方法](../.agents/skills/epistat-research/references/idea_discovery.md)挑适用的思路。比如调查换过测量仪器，可以先查新旧测量是否可比，再判断跨期趋势能解释到哪一步。常规复现也可能有价值，但不能据此宣称原创。

判断新颖性或在研重叠时，查最新来源、核对最接近原文，保留时间、范围和未覆盖的信息。用公开方法词检索，可按需加公开锚点 DOI。无命中不能证明原创。

```cmd
scripts\run.cmd radar quick --query "complex survey nonresponse calibration finite degrees of freedom" --as-of YYYY-MM-DD
```

## 模式 2 · 正式选题与证据归档

在确认主课题以前，先按[独立探索、比较与停止](selection_competition.md)准备研究内轮次，合并独立原答，冻结初池并取得独立初读。后续原件、检索与比较都属于本轮记录。

```cmd
:: 先建立独立轮次。已准备的同一轮次不重复创建。填入实际候选并冻结为同目录的 initial_pool.json。
.\.venv\Scripts\python.exe scripts/research_ideas.py prepare --study <study> --name first-pass --as-of 2026-11-22

scripts\run.cmd selection <study> --explore first-pass
:: 收齐独立探索原答并保存初池后，生成全部候选的中性请求。
scripts\run.cmd selection <study> --blind-pool first-pass

:: 1. 持久化 8 个公开渠道的全景扫描（--sources all 可加 Europe PMC）与锚点引文滚雪球
scripts\run.cmd radar scan --query "<method query>" --as-of 2026-11-22 --output studies/<study>/literature/radar_landscape
scripts\run.cmd radar snowball --doi "<anchor_doi>" --as-of 2026-11-22 --output studies/<study>/literature/radar_snowball

:: 2. 导出 5 角度对抗检索计划与元数据草稿（草稿故意留空 supported_claim，须真实阅读后填写）
scripts\run.cmd radar query-plan --facets studies/<study>/protocol/facets.json --as-of 2026-11-22 --output studies/<study>/literature/query_plan
scripts\run.cmd radar export-evidence --scan studies/<study>/literature/radar_landscape --study-dir studies/<study> --output studies/<study>/literature/evidence_draft

:: 3. 本地离线 6 分面 + 校准后 E5 跨中英语义冲突与候选池近邻去重（私密草稿不入共享向量缓存）
scripts\run.cmd radar check-overlap --candidates studies/<study>/protocol/idea_cycles/first-pass/initial_pool.json --scan studies/<study>/literature/radar_landscape --semantic --output studies/<study>/reports/overlap_audit

:: 4. 独立复核后校验 v2 选题轮次（完全兼容历史 schema_version=1 轮次）
.\.venv\Scripts\python.exe scripts/research_ideas.py validate --study <study> --input studies/<study>/protocol/idea_cycles/first-pass/cycle_final.json --output studies/<study>/protocol/idea_cycles/first-pass/validation.json
```

立项模式核心约束：覆盖全部 5 条通道（或写明 `gap_reason`）、冻结 `initial_pool.json`、跟踪 6 分面及多轮修订链、禁止 `scoop_risk="high"` / `direct_overlap` / 未读占位符入围、**全程禁用不透明新颖性分数与 Elo 分**、多候选入围须做换序成对权衡比较，并填写 `templates/anchor_paper_matrix.csv` 后送独立上下文审查。

---

## 验收边界

无论是模式 1 的思考卡、雷达快查，还是模式 2 的本地 E5 语义审计与 v2 结构校验，**均只负责启发思路与防撞车初筛，绝不证明新颖性、全文已读或统计推断正确**；`scientific_review_status` 保持 `UNVERIFIED`，`novelty_status` 仅允许 `PROVISIONAL` 或 `UNKNOWN`。正式实验前仍须通过独立内容审查与 `epistat plan-review`。

先看雷达报告的 `abstract_review`。多来源摘要有不同非空版本，或旧合并记录缺少逐来源文本时，检索仍保留题名等线索，摘要退出自动评分。合并记录的 `abstract` 为兼容旧接口保留的预览。用 `source_observations` 与原始回包核对版本，跨次查询按报告里的检索清单分别回查。差异也可能来自版式或摘要截断。即使只有一个版本或各来源文字相同，仍须核对论文原件和实际论断。

每次检索按原始回包核对来源明细。同一渠道的引用与相关文献可能来自两份响应，不能共用一行摘要。回包与明细不匹配时，从原件重建后才能用于证据登记。旧记录的空值 `null` 表示缺少可核对的文本，区别于明确返回的空字符串。后来的来源不能补齐旧回包缺失的文本。外部记录内嵌内部课题来源时停止回放。软件仓库的说明如有分歧，只用仓库名参与匹配，防止说明通过标题重新进入评分。

### 保留检索证据的原始状态

新检索的条目只作线索，元数据先记为 `UNVERIFIED`。旧记录缺失或无法识别核实状态时记为 `UNKNOWN`。检索日期取留存的开始时间，文献截止日期单列。没有开始时间就列出缺口，不能用导出当天或文献截止日补齐。

曾混入本地资料的条目，即使只在次级来源分类中留下痕迹，也不能计为外部文献。点名的内部对照只能作为本地查重材料，不自动变成已核实论据。外部条目指向的原始附件必须与扫描清单相符。校验失败时保留原件并重新核查来源。确认元数据、阅读全文、判断能否支持具体陈述和审核研究结论是四个独立步骤。

`scripts/research_ideas.py validate` 只允许把校验报告写回本题。更新原有校验报告可加 `--overwrite`，它不会替代候选表、原始材料、方法快照或其他任务记录。

按历史时点查新时，`--as-of` 表示文献覆盖截止日。检索在此后执行的，校验阶段会核对 `scan_summary` 对应的留存文件、实际开始日期和截止日。排除晚发表条目的依据是覆盖截止日。缺少依据时保留缺口，不把检索日期改早来通过校验。

从检索草稿整理完成轮次时，保留原始响应、扫描清单、摘要与结果记录。`scan_summary` 中的 `report_index` 指向本次扫描从 1 开始的来源序号，`manifest_sha256` 绑定同一轮的文件清单。登记的检索式、数据库、覆盖、来源类别、执行状态和响应文件要与这一条来源相符。允许补充缺口，不能删除原有缺口。失败检索不能提供命中。不同数据库可以共享同一条去重文献。内部记录只能使用原先点名的项目链接，检查旧记录不会再打开另一课题。

手工检索保留独立的原始证据和日期。旧检索草稿缺少来源序号或清单时，从仍在的原始扫描文件重新导出草稿，保留旧证据。目录、编号、标题和指纹不能代替对文献内容与论断支持程度的审阅。若原始记录不全，注明缺口。

### 同名论文、跨库来源与后续阅读

- 先按各自来源判断发表日是否在截止范围内。早发表和晚发表的记录分开，排除项保留对应检索和日期。新扫描合并重复项时，把各条来源的身份、日期和原始响应位置留在 `source_observations`。旧扫描只有合并行且无法恢复各来源日期时，保留原件作历史线索，不能把一个日期算给所有来源。
- 先核对 DOI、PMID、注册号和项目编号等稳定标识。共用一个标识而另一个冲突时，保留为不同条目待查。缺少编号的同名记录不能把两个有不同 DOI 的条目连起来。没有稳定编号或网址时，长标题与年份相同只作弱匹配。草稿中的编号必须能回到检索记录，不能用草稿自己建立跨库关系。
- 导入外部命中后，`snapshot_path` 和 `sha256` 继续指向匹配的原始响应。若多个检索命中同一作品，可用其中任一已关联的原始来源。保留相应的 `result_evidence_ids`。稿件、方案、内部结果、清单和扫描摘要均不能充当外部论文快照。
- 以阅读过的原文作为依据时，在本题登记对应的 PDF 或 DOCX，另在证据项填写 `reading_snapshot`，包含 `source_id`、原件的 `path` 和 `sha256`。校验使用本题的文献登记表核对关联，兼容本地与公共原件。原始检索响应仍保留。仅核过元数据或摘要时，保留实际阅读范围。阅读位置和论断是否得到支持仍须人或独立复核者查证。

后续原文的身份以匹配到的全部原始命中和登记记录为准。会逐类比较 DOI、PMID、试验注册号、arXiv、OSF、NIH 项目编号、代码仓库与 R 包名。一个标识一致不能抵消另一个标识冲突。草稿删掉标识或修改网址，不改变核对依据。共享的稳定标识相符且没有冲突时，允许原文换访问网址。如果一侧没有稳定编号，只能用原扫描与原登记共同保存的 HTTP 或 HTTPS 网址辅助对应。双方各有编号却没有共同标识时，须先核实二者的对应关系。该规则只核对留存记录，不能证明原登记无误或原文已阅读。
