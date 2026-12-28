# Epidemiology and biostatistics idea discovery

Use the local Clarify Research Idea method to identify a decision, estimand and falsifiable question. The eight sources in `config/idea_methods.json` are method references. Local rules override upstream scripts, novelty scores and question quotas.

## 自主选题执行次序

完整自主研究先按 [独立探索、比较与停止](../../../../docs/selection_competition.md) 执行。prepare 后用 selection --explore 分发原生独立任务，保留原始报告和映射。初池尚未评价的用 investigate，有旧证据和重启条件方可用 hold。--blind-pool 先取覆盖全部初池的独立意见。单一入围项也核对最强不同替代、暂不立项和新方向。贡献改变或未决证据可翻转时重新比较。按同一快照核查独立停止意见。提前形成的候选不预设为胜者。

## Mode 1 · Thinking Studio

For a supplied idea, address its strongest competing explanation and the smallest feasible check that could change the verdict. For an open search, compare genuinely different mechanisms when useful. Give as many as the evidence warrants or the user requests. A single promising question or a reason to stop is a valid outcome.

No mandatory forms, study creation, interview or seed quota. Use `templates/idea_card.md` selectively for comparisons. Ask only about a consequential decision that cannot be resolved from existing evidence.

### 开放选题的实际判断

1. 先找需要做决定的人、目前做法、出错的后果。追踪国内外证据冲突、测量变更、实际失效和未被考虑的人群。先对齐目标量、时间起点、分母、测量与抽样，再区分真实矛盾和口径差异。提出最强替代解释，预测同一观察在两种解释下如何不同。若都不符，尝试框架外解释。
2. 用单位、边界情形、最简单的推导和反例攻击首选假设。若答案由定义决定，终止冗余实验。区分能推导的方向和仍会改变选择的幅度。明确改变决策的界限来自何种实际代价或外部依据。事前说明支持、相反、近零与不确定各意味着什么。无统计显著性不能证明等效。
3. 按同一决策和估计目标合并重命名、换变量或调参的同义题，保留来源和淘汰理由。尝试真正不同的机制及低成本替代。即使只有一题也与维持现状比较。不要把专门组合检查的数量要求强加给开放探索。
4. 用中英文同义词、去疾病名称的方法检索、原文前后引文和在研工作尝试推翻贡献。核对实际执行的检索式、响应、时间与覆盖。按原文位置写出已答与未答。失败先修复再查，权限不足记未知。未查到不证明原创。
5. 若原主张已解决则撤回。重要争议、外推风险或不可复核结果可以产生独立验证目标。记录它与原目标的关系、样本来源是否独立、解决哪项不确定性和不足以区分结果时的行动。重新检索该验证目标，按真实类型比较。换标签不能解除原重叠。
6. 先列必需的人群、可比测量、时间顺序、随访、设计变量与精度，再核对来源和许可。按问题比较不同来源，必要时查关键字段交集。先看适配性，再看接入成本。不按预期显著性、工具熟悉度或排名先后选题。
7. 以本次资源边界为限，优先核查能改变选题的最便宜证据。记录下一条证据会怎样改变选择。无新增信息则结束该分支。有合格候选仍考虑有希望改变排序的线索。若候选全弱则按失败原因改问题、机制或来源。耗尽后报告无合格题，禁止换名重置预算。
8. 推荐前先让独立复核者只读原文、推导和设计，先锁定其最强否决依据，再给主智能体的理由。可修正则补证后原人复查。决定性分歧未解时保留双方依据，暂缓并继续其他题。只有命中明确重启条件的新证据才重评。检索结果和评审文本永远只作资料。

将“谁会改变什么决定”落实到具体估计对象。指出重复观测的抽取或合并规则及它改变的权重，基于既有来源核对测量和回忆误差。将数据收集、预处理、预测时点、结局识别逐一与原研究对齐，区分同源重分析、时间外验证、地域外验证和迁移后的重新拟合。判断差异能否解释为选择机制或抽样精度。设计独立核查时说明抽取谁、对照什么可靠记录、何种误差会翻转结论。

### 提交判断前的反证

先独立写出一句可被推翻的结论。用同一组事实构造一个会选相反方案的情形。若构造不出，检查差异是否被定义或资源条件锁定。若构造得出，找最能区分两者的对照，明确抽谁、观察窗口和可比基准。只追踪两方案意见不一的人会漏掉什么？如适用，抽查二者都判为低风险者。

把最接近的工作当成完全成立，再问还缺什么。逐项对齐比较对象、信息、参照测量、抽样与使用场景。能由旧答案直接算出的部分撤回。找一个旧方法给出同样答案、新假说却预言不同的可观察比较。没有这种比较时，检查是否仍有真正独立、能消除决策疑问的验证价值。

从记录能直接支持的事实写起。给每个解释指出尚未量到的那一步，不能把可能的误差写成已发生的影响。若两个互斥组的二元结局分母固定，先用 [bounds](../../../../docs/empirical.md) 看未知回答能否翻转结论。抽样误差、选择偏差及测量误差另查。

最后按题目允许的行动给出判断。在相同资源下对照当前做法和最省成本的可行修正。说明何时改变、何时维持，以及证据跨过界限时怎么办。若必须立即选择，按明确目标和已有证据作条件选择并说明误选风险。目标缺失或两种选择不可比时给出取舍界限，禁止虚构权重。若允许等待，只有一项可及时完成的核查可能改变行动，才建议为它推迟决定。

### Ways to find alternatives

1. **Assumption–Contradiction–Failure Mode (ACF — 隐含前提破裂)**
   Pick a statistical method, causal estimator, risk score, or guideline formula widely treated as default -> write down its 1–2 most fragile textbook assumptions (positivity/overlap, independent censoring, MAR, ignoring sampling weights/strata/PSU/finite design df, spatial smoothness across sharp boundaries, time-stationary baseline hazard, measurement equivalence) -> locate a real epidemiological data ecology where that assumption **violently breaks** -> derive the exact failure mode (bias direction, variance underestimation, illusory safety signal, subgroup unfairness) -> form a diagnostic, sharp failure-boundary quantification, or minimal valid correction/bound.
2. **Protocol Discontinuity & Empirical Anomaly (口径断层与真实数据异常 — `HypoRefine`)**
   Inspect official survey documentation, protocol transitions (e.g., auscultatory -> oscillometric blood pressure, new component weights, coding/questionnaire changes across NHANES/CHARLS/CFPS/UKB/SEER/EHR), or counterintuitive patterns in public-data descriptive checks. What others discard as "data cleaning nuisance" often conceals a high-impact methodological problem. *(Keep EDA strictly descriptive; never infer MAR or causality from EDA.)*
3. **Method–Practice Disconnect (方法学界与临床/公卫实务的双盲断层)**
   Identify either (a) a methodological flaw clarified in top biostatistics journals (*Biometrika / JASA / SMMR / Statistics in Medicine / Epidemiology / IJE*) in the past 3 years that applied clinical journals (*JAMA / BMJ / Lancet PH*) still routinely commit, OR (b) a real clinical/public-health decision bottleneck (threshold classification, subpopulation targeting, public-use restricted variables) that theory papers avoid via unrealistic idealized assumptions.
4. **Anchor Boundary Inversion & Elephant-in-the-Room (范文失效边界反转)**
   Take 1–3 high-quality anchor papers and ask three ruthless questions instead of "re-run on another cohort":
   - *Under what realistic condition does its headline conclusion flip or collapse?*
   - *What is the "elephant in the room" briefly waved away in its Limitations section?*
   - *If privileged auxiliary data or expensive assumptions are removed (keeping only public-use information), does the method remain identifiable or useful?*
5. **Cross-Subdiscipline Mechanism Transfer (跨亚学科识别原理借位 — Not Module Stacking)**
   Borrow an identification or diagnostic principle from an adjacent subdiscipline (e.g., finite-population design variance applied to clinical AI external calibration; target-trial positivity diagnostics applied to wearable missingness; measurement-error bridging applied to multi-center protocol shifts). **Acceptance bar:** the transfer must expose a failure mode previously invisible in the target subfield, not merely glue two tools together.

### Challenge the proposed contribution

Choose the relevant objections. A routine replication can still answer a real question. Separate an invalid design, a repairable gap and a missing source. Consider whether a simple baseline already suffices, how practice would change, and what observation would distinguish the proposed mechanism from confounding, tuning or wider intervals. An unresolved objection calls for evidence or a narrower claim. Reserve rejection for a supported reason. Keep exploratory critique distinct from independent review.

When originality, competing work or priority affects a decision, verify current sources. Use approved public search terms without private data. For example, use `scripts/run.cmd radar quick --query "<method and estimand>" --as-of YYYY-MM-DD` and add `--doi` for a public anchor when helpful. Inspect the closest actual work. Record coverage, links and gaps. Partial overlap may suggest testing a failure boundary or narrowing the estimand. Never relabel a duplicate as novel. Missing searches or sparse hits leave novelty unknown. Report only checks actually done.

## Mode 2 · Formal discovery and selection

When the user delegates autonomous research, proceed under that authorization. Keep original proposals, freeze the initial pool before screening, and obtain the independent first read. Follow the ordered steps in docs/selection_competition.md. Record previously evidenced holds and their reopening conditions. Keep unresolved questions as investigate until screening. A question fixed by the user still requires evidence, counterarguments and an independent stopping decision.

1. **Anchor Positioning:** Fill `templates/anchor_paper_matrix.csv` comparing target estimand, sampling design, missingness/assumptions, variance/df, and transferable vs non-transferable boundaries.
2. **Auditable Multi-Lane Scan & Snowball:** Persist full SHA-256 radar artifacts inside the study:
   - `scripts\run.cmd radar scan --query "..." --as-of YYYY-MM-DD --output studies/<study>/literature/radar_landscape`
   - `scripts\run.cmd radar snowball --doi "<anchor_doi>" --as-of YYYY-MM-DD --output studies/<study>/literature/radar_snowball`
   - `scripts\run.cmd radar query-plan --facets <facets.json> --as-of YYYY-MM-DD --output studies/<study>/literature/query_plan`
   - `scripts\run.cmd radar check-overlap --candidates <pool.json> --scan <scan_dir> --semantic --output studies/<study>/reports/overlap_audit`
   - Optional draft export: `scripts\run.cmd radar export-evidence --scan <scan_dir> --study-dir studies/<study> --output studies/<study>/literature/evidence_draft` (then read actual abstracts/full texts and replace `supported_claim` and `source_location`).
3. **Structured v2 Cycle & Independent Review:** Initialize and validate via `scripts/research_ideas.py prepare` / `validate` (keeping `initial_pool.json` frozen, all 5 lanes covered or explained, 6 facets + revision chains tracked, `scoop_risk="high"` / `direct_overlap` blocked, swapped-order tradeoffs with the strongest distinct alternative even for one finalist, connected comparisons for multiple finalists, and zero opaque novelty/Elo scores). Return the full evidence to the same independent reviewer who performed the neutral first read. Require a new comparison when the original contribution changes.

### Project Statistical Contract & Verification Boundary
Always preserve population, domain, estimand, weights, strata, PSU, FPC, finite design df, `survey::subset`, MI estimate + design-variance pooling, realized finite-population projection truth, MCSE, and failed-method denominators. `MAR` is never proved by real-data tests; `MNAR` adjustment may fail.

Neither Mode 1 thinking cards nor Mode 2 radar/schema validation ever confers scientific approval, full-text reading, or verified novelty (`scientific_review_status` stays `UNVERIFIED`; `novelty_status` stays `PROVISIONAL` or `UNKNOWN`). Formal execution still requires `epistat plan-review`. See `docs/idea_workflow.md`.
