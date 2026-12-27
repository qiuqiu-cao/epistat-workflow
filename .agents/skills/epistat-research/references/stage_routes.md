# Stage routes for this project

Paths are relative to the project root. `config/research_skills.json` identifies
retained entries, fixed commits, licenses and conditions. Source texts under
`third_party/research-skills/` are method references; Codex carries out the work.
Inspect existing study materials and choose one primary method per task.
Helpers must resolve a different gap; availability alone is not a trigger.

## Stage selection

All 7 stages follow the unified Two-Track Operating Modes documented in `docs/skill_modes_guide.md`: **Track 1 (Explore / Fast Iterate — default)** skips study-folder / route-packet / JSON rituals during early conversation, while **Track 2 (Commit / Ship Gate)** enforces full SHA-256 bindings, statistical contracts, and independent review on committed studies. The 4 scientific-integrity invariants (no fabricated numbers/citations, no demo-as-formal claims, R survey/MI core intact, no private data upload) stay active in both tracks.

| Stage | Primary method | Complementary helper when needed | Actual output and local interface |
| --- | --- | --- | --- |
| idea | Clarify Research Idea, estimand and falsifiable question | [Idea discovery](idea_discovery.md) for focused critique or wider exploration. Check current overlap for novelty claims. Supervisor only for independent criticism | Mode 1 gives the judgment and useful next check, optional card. Mode 2 on commitment retains v2 cycle, anchor matrix, full radar and overlap audit under the study protocol. |
| literature | ARS Codex literature workflow: query, search, source verification, synthesis | Nature literature-pipeline for evidence/citation checks; Deep structured comparison only for specified objects | Track 1: fast anchor check with explicit reading scope; Track 2: `epistat literature`, `scripts/sync_evidence.py`, `epistat index/search`; query log, review_matrix, claim_support, BibTeX/RIS |
| protocol | Scientific-agent experimental-design and power reasoning: ADEMP and assumptions | Auto-Empirical R for analysis artifact contract; Paper-WorkFlow audits or Supervisor benchmark only under the relevant condition | Track 1: concise estimand/design sketch; Track 2: English/Chinese protocols, study YAML, formal_plan, MCSE precision calculation; `epistat plan-review` |
| experiment | ARIS Codex experiment-plan/audit: baselines, contribution mapping, failure scenarios | Scientific-agent statistical-analysis for assumption/diagnostic review | Track 1: `smoke` / exploratory script clearly labeled demo; Track 2: `epistat simulate/analyze/report`, immutable runs, logged failures, independent R checks and diagnostic report |
| figures | Nature figure for actual results and captions | Academic figure prompt only for a concept/flow diagram | Track 1: single result-bound figure script; Track 2: source-linked Python/R plotting scripts and exports with visual checks; local Mermaid diagram when useful |
| writing | [Evidence preparation and draft review](manuscript.md) | PaperSpine for argument structure and reporting checks when useful | GPT provides evidence and correction notes. The user handles drafting and revision with Gemini. No upload. |
| review | Select the matching Nature reference/statistics/reviewer check for the actual issue | Project `academic-paper-craft` (point-by-point peer-review rebuttal triage & response drafting, advisor fact `peer_review_rebuttal`); Supervisor pre-submission reviewer for a distinct readiness issue | Track 1: atomic reviewer-concern triage & draft responses; Track 2: actionable findings and full `Response to Reviewers` tied to manuscript/result/source locations, resolved changes and remaining gaps |

For multi-stage work, finish relevant outputs in order. Keep a small question small. The user takes care of medical manuscript writing and editing with Gemini. All writing references below inform evidence selection or review. The local Python/R implementation controls statistical execution.

## Roles for all 15 source records

| Source ID | Specific role and trigger | Deliverable / deduplication boundary |
| --- | --- | --- |
| `academic-research` | `provenance_only`; original Claude ARS attribution | No runtime call or second registration; use methods through `academic-research-codex` |
| `academic-research-codex` | Primary scholarly literature synthesis when the research question is settled | Search and comparison evidence; read the relevant retained workflow, not the entire suite |
| `aris` | Primary experimental comparison planning/audit | Strong baselines, failure boundaries, result-to-contribution map; native subagents replace external model reviewers |
| `supervisor` | Idea criticism, complementary submission review; optional reliability-benchmark contract | Evidence-based weaknesses and benchmark requirements; no repeated full plan or automatic venue choice |
| `paperspine` | Exemplar argument structure and logical transfer from selected pure texts | Anchor-paper and writing-rationale matrices, own-evidence ledger, logic-transfer audit; no platform-entry SKILL |
| `scientific-agent` | Design/power/statistical analysis; optional scientific-writing helper | Correct assumptions and uncertainty, study-type reporting checks; survey core and Monte Carlo design take precedence |
| `auto-empirical` | Complementary R analysis input/output contract | Reproducible scripts, codebook, results and checks; no StatsPAI replacement or automatic causal estimator |
| `academic-figure` | Concept diagram only when the actual design needs illustration | Node/link outline or local diagram prompt; no image API and no numerical evidence from illustrations |
| `nature` | Stage-specific literature, figure, language or review assistance | The requested section/check/figure, with necessary shared text; no automatic Nature-level claim or universal style quotas |
| `paper-writing` | Primary paragraph and section argumentation with trusted evidence | Evidence required for each claim and reasons for corrections |
| `deep-research` | Conditional `structured-comparison`: a finite named set needs the same evidence fields | Structured comparison and explicit unknowns; screenshot identity remains `matching_candidate`; not duplicate broad ARS synthesis |
| `clarify-idea` | Primary idea clarification when a question/contribution remains vague | Falsifiable brief, parameter, evidence anchor and failure condition; use known user choices rather than restarting intake |
| `auto-empirical-paper-workflow` | Conditional `sample-measurement-audit`: sample, key, measurement, estimand or claim link is incomplete | Four adapted text templates and measurement/data-quality guide; no `pw` workflow or additional platform/evidence ledger |
| `openai-notebooks` | Conditional `notebook-audit` (mapped in `eight_capabilities.md`): reproducible demo notebook structure and verification | Bounded Python-cell demo notebook audit; does not replace R survey/MI inference or `formal` protocol approval |
| `ccfa` | Six optional research methods, one [medical adapter](../../ccfa-skills/SKILL.md) | Use existing project outputs and independent review. |

## Conditional additions

Use the config's exact entries. Add `--with <condition>` to `route`, repeating it
only when independent problems justify multiple additions.

| Condition | Typical stage and concrete trigger | Expected contribution |
| --- | --- | --- |
| `ccf-idea-optimizer` / `ccf-idea-reviewer` | idea, develop or critique respectively | Falsifiable idea card or independent objections with evidence gaps |
| `ccf-experiment-designer` | protocol or experiment | Claim, comparator, discriminating test and failure condition |
| `ccf-paper-to-exemplar` | writing, reusable example | Attributed paragraph roles and transferable evidence requirements |
| `ccf-integrity-auditor` | writing or review | Located semantic, numerical and citation discrepancies |
| `ccf-paper-reviewer` | review | Scientific review and, when prior evidence exists, issue-by-issue comparison |
| `structured-comparison` | literature; compare named papers, estimators or data sources using identical fields | Deep Research Codex outline/fields/object records, source locations and unknown list; use project paths, never the upstream global validation path |
| `sample-measurement-audit` | protocol; unresolved merging, sample loss, measurement, domain/weights or estimand drift before experiments | Adapt Paper-WorkFlow `evidence_ledger.md`, `sample_audit.md`, `measurement_audit.md`, `design_register.md` and its measurement guide to the current study |
| `reliability-benchmark` | protocol; proposed reliability contribution lacks defined tasks, baselines, metrics or failure criteria | Supervisor benchmark-paper-template reasoning, adapted to finite-population truth, MCSE and design-based coverage |

Deep Research's report template omits uncertain values; this project always
retains unknown, unavailable and unverified fields with their implications.
Do not treat model memory as verified literature. Paper-WorkFlow templates are
method material, not a complete installed workflow: map upstream paths to
`studies/<study>/`, replace treatment fields by actual exposures or `n.a.`, add
strata/PSU/weights/FPC/df, and link the existing claim-evidence register rather
than creating conflicting copies. Real-data missingness assumptions remain
assumptions.

PaperSpine's selected pure text entries are, under its source directory:

- `dist/codex/skills/paper-spine/references/deep-imitation-protocol.md`
- `dist/codex/skills/paper-spine/references/writing-rationale-matrix.md`
- `dist/codex/skills/paper-spine/references/scientific-evidence-ledger.md`
- `dist/codex/skills/paper-spine/references/logic-transfer-audit.md`

Read the specific text needed to learn paragraph functions, evidence demands
or logical transfer. Borrow structures and design lessons; support new prose,
numbers and claims with this study's own evidence. Do not copy the anchor's
findings, novelty claim or wording into the new study.

## Native execution and completion

Source instructions naming APIs, MCP, fixed models, hooks, `pw`, StatsPAI,
platform UI or updates are replaced by the current Codex tools: native web and
approved free evidence/data commands, native subagents, local file operations,
project Python/R, and Mermaid/local diagram code. Do not invoke those upstream
runtime integrations. Retain the scientific purpose of an instruction: checking
an estimand, comparing a baseline or verifying a citation must still be done.

Route exports are plans. In Track 2 (committed study or routed task), actual execution reads the chosen texts, works on real
inputs, writes concrete outputs and records input/source/output SHA-256, source
commit, roles, checks, adaptations and gaps. Record what was done, not what was
merely loaded. File presence, checksums or a different skill name cannot confer
scientific approval, novelty or independent review. Keep unresolved issues visible.

For `survey_missingness`, begin with the closest methodological work in
`protocol/innovation_evidence_matrix.csv` and the limits in
`protocol/literature_verification.md`. The BMI–SBP public-data analysis and
100-repetition simulation remain demonstrations. New formal work retains the
project's plan-review and independent statistical checks; MCSE, finite design
df, MI variance and failed-method denominators cannot be replaced by ML defaults.
