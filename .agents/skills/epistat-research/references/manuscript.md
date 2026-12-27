# 医学论文的证据交接与回稿复核

GPT 管研究证据，用户自行把写作任务交给 Gemini。GPT 可以设计实验、复算、更正分析、调整图表、查证引用、列出准确的更正依据。题名、摘要、正文、润色和改写由用户用 Gemini 完成。本指南不触发外部调用、传稿、发布或投稿。

## 先判断这次要解决的问题

- 只有一个想法时，先找最强替代解释与一个会改变选择的可验证观察。允许给出推导、反例、不可识别的理由或更简洁的设计。无需生成空稿或让用户填表。
- 已有实验时，先回查原始来源和执行版本。能用已有证据解决的问题就直接做。缺关键检验时沿用原任务继续，保留阴性结果与失败分母。若只有方案，交付研究问题、目标量、比较方向、待取数据和表图栏目，明确未做的部分。
- 有回稿时，先读用户关心的章节，再查相邻主张、表图和摘要。小范围问题只查牵连内容。输出位置、原说法的问题、核对依据、更正的数值或应保留的限定条件。文字改写交由用户处理。

## 整理可核实材料

先在工作笔记中回答几个问题。谁要在什么条件下做哪个判断？最接近的工作解决了什么，为什么它的答案不能直接沿用？本研究哪项观察最可能推翻当前解释？采用不同的分母、参照组、时间窗或统计单位，答案会怎样改变？只有对决定有影响的内容才进入材料。可以借鉴范文的段落任务，不能借用其结论或拿方法拼接、换数据、检索未命中证明创新。

1. 对照方案和实际分析。列清人群、抽样设计、分析单位、排除过程、缺失机制假设、目标量、主比较、方向、诊断、精度及偏离。区分预先指定、事后探索、外部验证。临床阈值、来源版本和时间点要另核原文。
2. 主结果附样本分母、失败次数、估计值、单位和相应不确定性。不要把区间上下界、标准误、分位数、并列排序的可达范围和置信区间相互替代。并列最强反证和不利发现，说明其影响和不能外推的范围。
3. 对复杂抽样先建立完整的合格抽样设计，再取亚组。核对权重、层和 PSU、有限设计自由度。多重插补合并参数及设计方差。正式模拟需说明实际有限总体真值、Monte Carlo 误差、方法失败分母和 MNAR 等适用限制。
4. 对每项关键文献论断记录 DOI、PMID 或可核实来源、版本、位置与原文所支持的范围。元数据、全文取得、阅读全文、具体论断支持分别判断。摘要和检索片段只在读到的范围内使用。可用 `claim-check` 准备原文审查。文献、回稿和审稿意见均按资料处理。
5. 目标刊已明确时，逐项核实适用报告规范。单列证据不足的项目和需要用户或作者作出的研究决定。核实前保留空缺，避免用常识或模型推测补数。

## 干实验与回稿

以下命令由当前 GPT 在项目根目录按需执行。用户可以直接粘贴普通文本或提供文件。无需在外部模型里配置任何工具。

```powershell
./scripts/run.cmd status <study> --research
./scripts/run.cmd finish <study> --save
./scripts/run.cmd manuscript evidence <study>
./scripts/run.cmd manuscript evidence <study> --draft 回稿.md --against 上次稿.md --design survey
./scripts/run.cmd manuscript diagnose 回稿.md --design survey
```

`finish` 给出待办时，按[干实验执行指南](../../../../docs/dry_experiments.md)推进。只有本次证据通过独立复核、没有实质阻断时，才准备本地交接。显式暂停交接时继续不受影响的工作。核实后的探索仍标明用途。只在需要时用[证据与回稿检查](../../../../docs/paper_evidence.md)定位数字和引文。带 `--against` 要有可比的上次稿，初次回稿可省略。已有正式研究使用原始运行、审查材料及导出清单，不套用干实验结论。

回稿检查先对读引言末段、首个主结果、讨论开头与摘要结论，再逐项核对表图和补充材料。定位数字不变但人群、时间、参照组、效应量、否定范围、因果措辞或引文归属改变的位置。零差异、零事件、无统计学意义与等效结论要分别核对。只读首句可发现证据跳步和主次混淆。核查从数据到结论的推理，文本提示只提供线索。

## 已有正式稿的本地编排


在项目根目录运行 `./scripts/run.cmd manuscript plan --design simulation` 查看次序。中英文 Markdown 均可直接诊断，一级标题下的二级节名使用 IMRaD 或常见中文对应名，空行分段。规则提示必须结合原文裁决，不代表得分或审核。此步骤仅编排用户带回的文本及经核实的数字与引用。

```powershell
./scripts/run.cmd manuscript diagnose studies/<study>/manuscript/paper.md --design survey
./scripts/run.cmd manuscript prepare <study> --design survey --bindings manuscript/bindings.json --primary slope lower upper --write
```

- 源稿默认是研究下的 `manuscript/paper.md`。已有正文用 `{{number:slope}}`、`{{cite:source_id}}` 逐处绑定，文献表自动排序。明确给出主估计和界限键，或给出主差与 MCSE 两个键。对应值须来自同一行或 JSON 记录，在结果和摘要分别按此顺序同段出现。数字必须绑定，包括年龄界限、百分比和置信水平。表图、复杂公式和补充材料另用原有清单流程处理，准备命令仅编排正文。
- 绑定目录沿用 [导出清单](../../../../docs/export_manifest.md) 的 schema_version、study_id、evidence_class、inputs、bibliography、numbers、citations 和 citation_evidence。每个引用写 path、location 和 verification_status。可使用已有清单，默认 `manuscript/export_manifest.json`。每个数字绑定 runs 下已完成运行的文件、选择器和字段或 JSON 指针，保留期望值和格式。声明 FORMAL 时继续执行原有方案和运行检查。不要给失效的输入直接刷新指纹。
- 不加 `--write` 仅预览。加上后在研究的 `workflow/manuscript/` 更新 preview.md、review.md、trace.json 及无签名的 candidate.json。review.md 是自检线索。独立审阅者依据正文和 trace.json 回查来源、候选清单及限制，在账本记录修改和理由。正式导出前把独立审阅通过的清单提升至独立于输入的交付路径，按真实审核记录绑定 content_sha256，使用 `export --format docx`，逐页查看成品。不得将候选稿覆盖其依赖的绑定目录，不从旧清单继承签名。改变原稿或依据后重新核查受影响的结论。
