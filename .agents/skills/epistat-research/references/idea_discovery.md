# Epidemiology and biostatistics idea discovery

Use the local Clarify Research Idea method to identify a decision, estimand and falsifiable question. The eight sources in `config/idea_methods.json` are method references. Local rules override upstream scripts, novelty scores and question quotas.

## Mode 1 · Thinking Studio

For a supplied idea, address its strongest competing explanation and the smallest feasible check that could change the verdict. For an open search, compare genuinely different mechanisms when useful. Give as many as the evidence warrants or the user requests. A single promising question or a reason to stop is a valid outcome.

No mandatory forms, study creation, interview or seed quota. Use `templates/idea_card.md` selectively for comparisons. Ask only about a consequential decision that cannot be resolved from existing evidence.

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

## Mode 2: Formal Commit Gate (ON-DEMAND — Only After User Commits to a Study)

**Trigger:** Only when the user explicitly confirms an idea from Mode 1 to commit as a formal study inside `studies/<study>/`.

**Mode 1 -> Mode 2 Bridge:** Before running full Mode 2 refinements, translate the surviving **and** killed Mode 1 seeds from the actual discussion or cards, without inventing discarded ideas, into an immutable `initial_pool.json` (`execution_status="planned"`) inside `studies/<study>/protocol/idea_cycles/<name>/` so later revisions remain traceable against the initial pool.

Once committed, lock provenance and full anti-duplication evidence before protocol design or coding:
1. **Anchor Positioning:** Fill `templates/anchor_paper_matrix.csv` comparing target estimand, sampling design, missingness/assumptions, variance/df, and transferable vs non-transferable boundaries.
2. **Auditable Multi-Lane Scan & Snowball:** Persist full SHA-256 radar artifacts inside the study:
   - `scripts\run.cmd radar scan --query "..." --as-of YYYY-MM-DD --output studies/<study>/literature/radar_landscape`
   - `scripts\run.cmd radar snowball --doi "<anchor_doi>" --as-of YYYY-MM-DD --output studies/<study>/literature/radar_snowball`
   - `scripts\run.cmd radar query-plan --facets <facets.json> --as-of YYYY-MM-DD --output studies/<study>/literature/query_plan`
   - `scripts\run.cmd radar check-overlap --candidates <pool.json> --scan <scan_dir> --semantic --output studies/<study>/reports/overlap_audit`
   - Optional draft export: `scripts\run.cmd radar export-evidence --scan <scan_dir> --study-dir studies/<study> --output studies/<study>/literature/evidence_draft` (then read actual abstracts/full texts and replace `supported_claim` and `source_location`).
3. **Structured v2 Cycle & Independent Review:** Initialize and validate via `scripts/research_ideas.py prepare` / `validate` (keeping `initial_pool.json` frozen, all 5 lanes covered or explained, 6 facets + revision chains tracked, `scoop_risk="high"` / `direct_overlap` blocked, framing-neutral swapped-order pairwise tradeoffs when `>= 2` shortlisted, and zero opaque novelty/Elo scores). Pass frozen snapshots to a fresh native reviewer subagent.

### Project Statistical Contract & Verification Boundary
Always preserve population, domain, estimand, weights, strata, PSU, FPC, finite design df, `survey::subset`, MI estimate + design-variance pooling, realized finite-population projection truth, MCSE, and failed-method denominators. `MAR` is never proved by real-data tests; `MNAR` adjustment may fail.

Neither Mode 1 thinking cards nor Mode 2 radar/schema validation ever confers scientific approval, full-text reading, or verified novelty (`scientific_review_status` stays `UNVERIFIED`; `novelty_status` stays `PROVISIONAL` or `UNKNOWN`). Formal execution still requires `epistat plan-review`. See `docs/idea_workflow.md`.
