# Interval runtime foundation v1

This separate development runtime preserves the existing statistical helpers and study runs. Acceptance of this implementation does not establish a new method, approve a formal protocol, or constitute external peer review.

## Run and inspect

After the coordinator installs the reviewed candidates, use the project statistical Python environment:

```powershell
.venv/Scripts/python.exe -B -m epistat.interval_runtime methods
.venv/Scripts/python.exe -B -m epistat.interval_runtime preflight --config templates/interval_runtime_config_v1.json --workers 2
.venv/Scripts/python.exe -B -m epistat.interval_runtime run --config templates/interval_runtime_config_v1.json --out studies/survey_mi_interval_v1/runs/dev1 --workers 2 --validation PATH_TO_FIXED_VALIDATION
.venv/Scripts/python.exe -B -m epistat.interval_runtime run --config templates/interval_runtime_config_v1.json --out studies/survey_mi_interval_v1/runs/dev1 --workers 2 --resume --validation PATH_TO_SAME_FIXED_VALIDATION
.venv/Scripts/python.exe -B -m epistat.interval_runtime read-legacy --checkpoint PATH_TO_OLD_CHECKPOINT
```

Keep Windows run directory names short. The run checks the resulting task path length; it does not change the operating system's long-path policy. `--max-tasks N` intentionally leaves a development run incomplete while retaining its full requested task set. Resume with the identical configuration, sources, dependencies and validation bindings.

## Supported configuration and methods

The schema version is 2. Configuration requires explicit, nonempty `methods` and `scenarios` lists, a positive integer seed, a finite-population linear projection target and a development phase. Each scenario contains a unique ID, repetitions, finite-population strata/PSUs/units, an integer PSU allocation and MCAR/MAR/MNAR missingness. Known SRSWOR FPC is used. Unsupported or unknown fields, nonlinear generator requests, duplicate methods, invalid PSU support and worker counts outside 1–8 are refused instead of being silently changed. The template contains two development tasks, one for each planned MAR30 allocation, with 20 imputations and 10 MICE iterations. It is not the 10,000-repeat main experiment.

| Method ID | Behavior |
|---|---|
| `complete_reference` | Restore the sampled original covariate, fit the weighted survey regression and its design variance. |
| `complete_case` | Construct the full survey design, then analyze the complete-case domain. |
| `mean_imputation` | Preserve the existing simple mean-imputation demonstration; this is not a proposed statistical innovation. |
| `mi_simple` | Existing ordinary MICE working model; arithmetic mean of completion estimates and MI variance pooling. |
| `mi_design` | Existing design-aware MICE working model, support checks, original point estimate and MI pooling. |

`complete_ref` and `CC` are accepted aliases. Multilevel MI, verified design-bootstrap MI and the candidate interval method are not implemented or validated. Requests for these methods, including the planned `mi_multilevel`, `mi_design_bootstrap` and `mi_interval_candidate` IDs, refuse the entire run before output creation. The method catalog records the limitations; a bootstrap stream is reserved, not executed. No cost estimate for B=199 or B=999 follows from this pilot.

The target truth is the census regression projection for the generated finite population. Truth enters coverage evaluation only; it does not calibrate estimates, variances, degrees of freedom or intervals. Missingness labels describe simulation mechanisms and do not establish MAR or causal effects in real data. The no-missing case explicitly uses the complete-data inference and zero between-imputation variance. This is an implemented special case, not a claim that legacy MI pooling at B=0 automatically preserves complete-data degrees of freedom. Existing helpers require positive variance; census zero-variance inference remains unsupported and is recorded as a failure.

## Random streams and results

R creates actual seven-integer `L'Ecuyer-CMRG` states. Sorted task IDs receive `parallel::nextRNGStream` streams; within a task, `nextRNGSubStream` separates population, sample, missingness, ordinary MI, design MI and reserved bootstrap components. Method/scenario order and worker scheduling do not change the assigned vectors. Development and formal phase vectors are distinct, but formal execution is closed. MICE is called with `seed=NA` after setting the assigned vector, avoiding a scalar reseed. These behaviors follow the [R stream documentation](https://stat.ethz.ch/R-manual/R-patched/RHOME/library/parallel/html/RngStream.html) and [MICE seed interface](https://amices.org/mice/reference/mice).

Each method record retains status, error, estimate, variance, SE, degrees of freedom, interval, coverage indicator, variance components, warnings and support diagnostics where available. Normal method failures retain null inference and an error, and count in the requested denominator with `coverage_indicator=0`. A complete checkpoint set can therefore include failed methods; completion is an execution property, not a successful scientific result. Reporting coverage should retain every requested attempt and report failures separately.

## Bindings and checkpoint checks

The manifest binds normalized configuration, method definitions, random vectors, executed Python/R and unchanged legacy helper bytes, package initializer when present, validation evidence and Python/R runtime/dependency fingerprints. R receipts retain the actual loaded namespaces; the hashed runtime dependency set is a conservative executable-code superset, not a claim that every file was semantically used. R executes frozen run code/config snapshots. Resume refuses changed configuration, source, dependency, validation evidence, RNG plans or frozen code bytes.

The expected task/method set is computed from the supplied lists. Missing, duplicated, extra, unregistered, malformed and inconsistent checkpoints are refused. SE/variance, variance decomposition, interval and status fields are checked. Already completed checkpoint bytes are preserved when resuming. Rejected attempts retain their corrupt or inconsistent files and probe logs. SHA-256 supports byte consistency; it cannot prove execution if an adversary replaces both results and all corresponding receipts.

Legacy checkpoint import is read-only and preserves the original records and scalar seed fields. It explicitly records `rng_verified=false`; old runs are not upgraded to CMRG or assigned new approvals.

## Resources, formal limits and validation

The runtime sets BLAS/OMP-related thread counts to 1 only in R subprocess environments. The supported pilot uses two R workers. Windows measurement tracks launcher and descendant PIDs every 20 ms, records kernel+user CPU time and `PeakWorkingSetSize`, sums CPU once per distinct PID and reports the maximum single descendant peak RSS. This is not simultaneous aggregate tree RSS. Short-lived unobserved descendants and incomplete final sampling can make the retained CPU/RSS measurements lower bounds. Python orchestration is excluded. The initial launcher-only CPU/RSS record is retained as invalid; it must not be used for costing. The final measured pilot is a hardware-specific development measurement, not a formal campaign timing or coverage study.

Formal requests return exit 2 with `FORMAL_CLOSED_FOUNDATION_V1`. Scientific novelty/effectiveness remain `NOT_ESTABLISHED`. The new formal schema/source-bound plan-review adapter and cumulative cross-run seven-active-compute-day resource account are not implemented. No legacy approval is reused. Opening formal execution requires a separately reviewed implementation and mature scientific method; a JSON flag cannot open this version.

Meaningful verification is in `tests/test_interval_runtime.py` and `tests/reference_interval_runtime.R`: independent coefficient/PSU-score variance formulas, enumeration of all small SRSWOR samples and FPC, finite-population truth, independent MI pooling and finite df, no-missing inference, rank/support/census failure boundaries, direct R CMRG vectors/draws, serial/parallel/resume equality, denominator retention, legacy preservation and adversarial checkpoint/source/validation checks. Retained logs and SHA bindings in the delivered report document actual execution. Tests are author-run implementation checks; the coordinator must obtain a fresh native-context review before installing candidates.

The optional document runtime configuration candidate updates only the installed renderer version/path. It was checked for path existence and `--help` execution, was not used by the statistical pilot, and does not constitute Word rendering or visual acceptance.
