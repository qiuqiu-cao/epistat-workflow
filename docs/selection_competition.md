# 自主选题的独立探索、比较与停止

轻量问答无需建档。用户委托自主发现并正式实施研究时，由主智能体负责以下全部操作，研究者只需处理确实需要本人的边界与审批。保留原项目的中英文反证、数据条件、原件核实、领域适配、统计设计和具名审批。选题通过只说明可向下一阶段提交。不能将新颖性、全文已读或研究结果标成已证实。

## 1　先独立提问题

从项目根目录使用项目环境。以下的 STUDY、NAME、日期和问题均须代入本次实际值。准备时自动产生 bindings/preparation.json。此后保持 cycle.json 和准备凭据不变。请求、初池和终池均须沿用准备时的日期、范围、方法与模板。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/research_ideas.py prepare --study STUDY --name NAME --as-of YYYY-MM-DD
.\.venv\Scripts\python.exe -X utf8 -m epistat selection STUDY --explore NAME
```

开放任务默认 open。只有用户已经明确给出具体研究问题，才能在 prepare 时附加 --fixed-question 和用户原问题。仅给疾病、方法、领域或数据偏好不满足此条件。固定问题仍需独立初读、最强替代和停止审核。不能在遇到困难后改模式。

--explore 产生请求，不会启动智能体。开放问题由主智能体实际调用三位各自隔离、未见候选和排序的原生探索者，使用 fork_turns="none"，分别发 evidence、practice、limits 对应请求以及一致的专业边界、用户约束、可用资源和检索截止日。按并发限制调度。分别寻找证据矛盾、实践需求和失效边界。不可把主评首选、现成候选清单、他人提案或旧稿发给探索者。让各自从原件独立提出机会、最可能的否决依据及最小核查。先收齐独立原答，再合并。不得由主智能体一人扮演多个角色、替他人填答或按题量凑数。核实原生状态、实际读源和角色独立性。只收到工作包、同一人换身份或没有可用的独立上下文，都不能宣称完成。并发槽已占满时，探索者完成后先释放空闲槽，再另开独立初读者。保留原答及审查人重返途径。

以下路径相对本题 protocol/idea_cycles/NAME。探索者只读，协调者原样保存各自交回的 JSON 至 origins/<lens>.json。已正式通过账本派发的写入一律经其指定 attempt 输出和验收路径。报告有 actor、request_sha256（取对应请求值）和 findings 数组。每项提供 question、decision、mechanism、source、check，均为具体文字，source 指向可核位置。允许空数组，另给 no_candidate 和 source 解释查过什么、为何没有。若全空且没有值得继续的证据，保留原答，报告无候选，不伪造正式初池。

## 2　冻结真正的初池

用准备件生成 initial_pool.json，保留模板方法绑定与 planned 状态，baseline_binding 为空。competition.coordinator 是协调者标识，competition.origins 按 lens 存 sha256 和 candidate_ids。前者为原答字节摘要，后者按 findings 顺序逐项映射至初池，两个独立发现确为同一问题才能映射同一编号。空报告也保留空映射。固定问题 origins 为空对象。保留合并依据，实际核对每项对应的决定和机制。新增问题走原有 iterations.additions，不重写初池。

初池每题保留原十项核心描述和六分面，补中性来源 locator 和 intent 对象。intent.kind 取 discovery、validation、extension，decision 为要改变的决定，endpoint 为实际终点，sample_basis 写预期样本与已有研究的独立性。初池不排胜负。tie 是比较保留字，不能用作编号。只改标题、标点或状态的相同问题不能充当竞争者，语义重复由复核者按原件核对。没有查清证据的 decision 用 investigate。使用 hold 必须有已定位的既往证据数组 evidence、题目的 evidence_ids、decision_reason 与 reopen_condition。保留来源标识和原件指纹。终池必须保留原证据编号、原有 reading_snapshot 及原 reopen_condition，允许补充原先未绑定的全文。确有改变判断的不同原件时，原审核人在 judgments 中原样引用 reopen_condition，补上 reopen_evidence_id 和 reopen_basis 才可重启。不能把曾经有反证的题改标为待查。正式终池使用原有四种去留状态。

exploration.unit 说明统一的独立问题计量口径。used、limit 用整数，按实际消耗和事前资源上限填写。预算至少覆盖已登记的问题，后续增加新问题必须计入。合并重名、换检索词、追加对照或修订不重复计题。budget_exhausted 仅当用尽为真。没有最低题数或最低轮次。用户给定资源不足时记录未决，不降低证据标准。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m epistat selection STUDY --blind-pool NAME
```

只向新的独立复核者发送这个请求和中性原始定位，先检查 locator 和措辞无倾向。候选须使用相同问题框架，证据可按实质需要不等量。复核者先逐个核原件、提出最强否决和缺掉的方向。保留第一轮原答 first_read.json，其 request_sha256 来自 --blind-pool，reviewer 不得是探索者或协调者。outside_option 是池外最有价值的替代或没有的依据。judgments 以全部初始 ID 为键，每项含 objection 和 decisive_check。先收回再交候选方案。不得从最终意见倒填。回报身份、阅读顺序及判断真实性须协调者亲核，工具无法认证真实身份和思考过程。

## 3　竞争、转向与停止

按原有流程生成 cycle_final.json。沿用初池的 competition 与 method_binding，绑定 initial_pool.json 的相对路径和摘要。first_read_sha256 绑定第一轮原答字节。完整保留候选和证据。关键变化按原有修订链记录。入围项 intent.kind、intent.decision 分别与 contribution 的相应字段一致。终池每项 hold 必须写 reopen_condition。

* choice.selected 和 alternative 分别为推荐题及最强不同替代。所有原始问题和新增候选先按相同决策价值、先例、可辨性、精度及机会成本比较。只剩一个入围题也要和有实质差异的最强替代直接换序比较，包括暂缓或否决的替代。仅有一个不同问题时 alternative 为 null。全不合格时两项均为 null。status_quo 说明与维持现状相比的增量，if_removed 说明去掉领先项下一步投入哪里，basis 解释最终取舍。警惕因资料方便或已投入时间而加分。
* 在 pairwise_comparisons 保留原正序判断和 reason。隐藏前一次答案重新换序判断，同时保存 reverse_winner_or_tie、reverse_reason 及真实的 swapped_order_checked。两次均用原候选 ID 或 tie。多项入围仍须连通。若换序改变判断，保留原分歧，交原独立复核者根据实际证据裁定。不得只调换键名。
* 开放选题的 choice.outside 写 different_mechanism、search_ids、finding、reason 和 status。拿掉领先项后实际检索此前池外的竞争问题，保留新检索和依据。所引 searches 项填写 purpose 为 outside 和与终池一致的 first_read_sha256，使用与初池不同的检索式。没有更优线索时 status 为 no_better_option，发现值得比较的强题则为 added 并填 candidate_id，关联该题唯一的真实新增记录。只有同一条池外检索实际命中的证据，同时用于该新增记录和相应候选，才可计为池外发现。池外检索零命中不能借旧检索的证据立新题。若受阻且可能改变排序，保持未决。不能反复修改现有课题来代替搜索其他问题。
* exploration.leads 列每个能影响选择的 test、change_if_found 和 status。初池的每条线索及其翻转条件须原样保留并逐项说明去向。open 表示尚待查，resolved 或 unavailable 要有对应 search_ids 与 disposition。失败不能充当核实完毕。若保留 next_evidence 及 change_if_found，二者需与同一线索对应。可改变决定的证据仍可查时优先核查，未能排除须显式保留。把理由写入 basis，真实填写 can_change_choice。预算耗尽也不自动消除异议。
* 原创主张收窄、验证独立性丧失、实际结局降为替代指标、精度无法改变行动、出现更好机会均触发重新比较。初池与现有 intent、人群、估计目标、假说、机制、相对差别、对照、数据可行性、最小核查或反证条件有变，由程序要求重审。初池已载明的 contribution.precision_basis 发生变化或被移除也要重审。首次补充精度依据不自动触发重比，仍须检查能否改变决策。对于新增题或文本未变而实质变化的题，由复核者另行指定。choice.reconsider 以题号为键，逐项写 change、alternative、tradeoff、search_ids，后者关联该题更新后实际核查的检索和迭代。重新核查最近研究和作用范围，再比较投入，允许维持、换题或全弃。涉及上述字段的文字修正也需留下复核依据。

重新比较用的 searches 项填写 purpose 为 recheck、同一 first_read_sha256，以及按题号记录的 rechecks 对象。每个值用项目 Python 对当前完整候选调用 epistat.competition.scope_digest(candidate) 得到。用 iterations 记录核查过程，所引检索必须首次出现于该题最后一次新增或修订之后的步骤。仅改变 intent 或复核者要求补查，也要另记后续核查。池外和重查均须有新检索编号与实际响应原件。不能复用初池已有的响应、全文或将同一响应兼用于两个目的。检索执行日 date 不能早于初池已知的检索日。重查日期不能早于修订及其前序步骤已登记的检索日。同一天内以实际操作记录核实顺序。文献覆盖截止日 as_of 另计。仅凭字段无法证明先后顺序和内容属实，复核需对照实际检索出处、时间和阅读记录。

## 4　原人复审与正式边界

把证据快照和方案交回原复核者。独立记录仍按 docs/empirical.md 绑定 selection.snapshot(cycle)。judgments 对全部候选填写原有四项意见、decision 和 unresolved，入围通过用 accept，暂缓用 hold，否决用 reject，同义题用 duplicate。遇到实质冲突保留意见和旧依据，补证并交原人再审。不能为得到一致而删除分歧。因界限改变而重评的题另填 after_change。

独立记录中的 stop 写 decision、selected、alternative、review_of_scope、outside_option、if_removed、basis、reconsider。审查者先独立判断最强替代、能否停止和若首选不可用应查什么，再核对主评理由。decision 仅同意停止时填 stop。reconsider 是额外要求重比的 ID 数组，可为空。固定问题另填 user_question 核对授权范围。若换序结果不一致，stop.order_review 以 epistat.convergence.fingerprint(pair) 为键，保存 winner_or_tie、reason 和 source_location。未解决则暂缓。

校验按 docs/idea_workflow.md 执行，再运行 epistat selection STUDY --cycle NAME。仅 reviewed 且 next_step 为 compare 的最终单题可进入正式方案检查。check_decisive_evidence 要查活跃证据，challenge_outside_pool 要查新方向，reopen_competition 要重比贡献，resolve_disagreement 要处理分歧。report_no_selection 允许没有合格题。系统只检查绑定和部分逻辑，缺实际查证一律保留限制。正式数据分析仍需具名审批。

旧轮次可用原入口核查，historical_only 仅表示旧制记录。新引擎不得替历史件补造探索者或批准记录。需要新正式审批时建立独立新轮次，保留旧编号、证据、既有预算和失败记录，重新绑定后申请具名审核。已经看过的真实结果必须声明，不得追认为事前决策。
