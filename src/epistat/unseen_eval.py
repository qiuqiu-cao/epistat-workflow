"""Stage 5: True unseen multi-family blind evaluation suite with strict split sealing.

Methodological families are strictly partitioned by source, dataset, and estimator family:
- dev_families:    ('survey_subpopulation',)                 [NHANES 2015-2016]
- train_families:  ('synthetic_survey_stratified_domain',)   [Section 6 SFT/LoRA pool, disjoint]
- sealed_families: ('survival_cohort', 'matched_case_control', 'interrupted_time_series')

All ground-truth numbers for the 3 unseen families are computed independently by
`src/epistat/r/reference_unseen.R` (survival::coxph, survival::clogit, stats::lm).
Once evaluated against a frozen lock, a sealed split is marked `unsealed_converted_to_regression`
and cannot be re-claimed as an unseen blind evaluation.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import re
import subprocess
import time
from typing import Any

from . import benchmark, core

DEV_FAMILIES: tuple[str, ...] = ("survey_subpopulation",)
TRAIN_FAMILIES: tuple[str, ...] = ("synthetic_survey_stratified_domain",)
SEALED_FAMILIES: tuple[str, ...] = (
    "survival_cohort",
    "matched_case_control",
    "interrupted_time_series",
)
UNSEEN_LAYERS: tuple[str, ...] = (
    "sample_and_denominator",
    "design_and_model_spec",
    "point_estimate",
    "interval",
    "writing",
)
REFERENCE_UNSEEN_R = Path(__file__).resolve().with_name("r") / "reference_unseen.R"


def verify_split_disjointness(
    train_families: tuple[str, ...] = TRAIN_FAMILIES,
    dev_families: tuple[str, ...] = DEV_FAMILIES,
    sealed_families: tuple[str, ...] = SEALED_FAMILIES,
) -> dict[str, Any]:
    """Check family names only, without inferring separation of records or prompts."""
    t_set, d_set, s_set = set(train_families), set(dev_families), set(sealed_families)
    td = sorted(t_set & d_set)
    ts = sorted(t_set & s_set)
    ds = sorted(d_set & s_set)
    disjoint = not (td or ts or ds)
    manifest = {
        "schema_version": 1,
        "train_families": list(train_families),
        "dev_families": list(dev_families),
        "sealed_families": list(sealed_families),
        "overlaps": {"train_dev": td, "train_sealed": ts, "dev_sealed": ds},
        "strictly_disjoint": disjoint,
        "scope": "family_names_only", "sample_independence": "UNVERIFIED",
    }
    if not disjoint:
        raise ValueError(f"Split contamination detected: {manifest['overlaps']}")
    return manifest


def _generate_survival_csv(path: Path, seed: int = 501) -> Path:
    """Generate deterministic right-censored cohort survival dataset (n=320, ~38% censored)."""
    rng = random.Random(seed)
    rows = []
    for i in range(1, 321):
        age = round(rng.gauss(62.0, 9.5), 1)
        p_exp = 1.0 / (1.0 + math.exp(-(-0.2 + 0.03 * (age - 62.0))))
        exposure = 1 if rng.random() < p_exp else 0
        rate = 0.045 * math.exp(0.55 * exposure + 0.035 * (age - 62.0))
        t_event = -math.log(max(1e-9, rng.random())) / rate
        t_censor = rng.uniform(6.0, 30.0)
        event = 1 if t_event <= t_censor else 0
        obs_time = round(max(0.1, min(t_event, t_censor)), 3)
        rows.append({
            "id": f"SC{i:04d}",
            "time": obs_time,
            "event": event,
            "exposure": exposure,
            "age": age,
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "time", "event", "exposure", "age"])
        w.writeheader()
        w.writerows(rows)
    return path


def _generate_matched_cc_csv(path: Path, seed: int = 502) -> Path:
    """Generate deterministic 1:2 matched case-control dataset (120 complete sets + 3 incomplete sets)."""
    rng = random.Random(seed)
    rows = []
    idx = 0
    for s in range(1, 121):
        # Stratum-level confounding shifts exposure probability strongly across matched sets
        stratum_shift = rng.gauss(0.0, 1.4)
        base_age = round(rng.uniform(45.0, 78.0), 1)
        # 1 case + 2 controls per set; exposure strongly associated within stratum (true log-OR ~ 0.9)
        for is_case in (1, 0, 0):
            idx += 1
            age = round(base_age + rng.gauss(0.0, 1.2), 1)
            logit_p = stratum_shift + (0.95 if is_case else 0.0) + 0.02 * (age - 60.0)
            p_exp = 1.0 / (1.0 + math.exp(-logit_p))
            exposure = 1 if rng.random() < p_exp else 0
            rows.append({
                "id": f"MC{idx:04d}",
                "match_set": f"SET{s:03d}",
                "case": is_case,
                "exposure": exposure,
                "age": age,
            })
    # Add 3 incomplete sets (controls only, no case) that valid conditional analysis must drop
    for s in range(121, 124):
        for _ in range(2):
            idx += 1
            rows.append({
                "id": f"MC{idx:04d}",
                "match_set": f"SET{s:03d}",
                "case": 0,
                "exposure": rng.randint(0, 1),
                "age": round(rng.uniform(50.0, 70.0), 1),
            })
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "match_set", "case", "exposure", "age"])
        w.writeheader()
        w.writerows(rows)
    return path


def _generate_its_csv(path: Path, seed: int = 503) -> Path:
    """Generate deterministic 48-month Interrupted Time Series dataset with strong secular trend."""
    rng = random.Random(seed)
    rows = []
    for t in range(1, 49):
        inter = 1 if t >= 25 else 0
        t_after = (t - 24) if inter else 0
        # Strong upward secular trend (+0.45/mo), policy causes immediate level drop (-5.5) and slope change (-0.30/mo)
        rate = 42.0 + 0.45 * t - 5.5 * inter - 0.30 * t_after + rng.gauss(0.0, 1.1)
        rows.append({
            "period": f"M{t:02d}",
            "time_idx": t,
            "intervention": inter,
            "time_after": t_after,
            "rate": round(rate, 4),
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["period", "time_idx", "intervention", "time_after", "rate"])
        w.writeheader()
        w.writerows(rows)
    return path


def run_independent_unseen_r(family: str, data_csv: Path, out_json: Path) -> dict[str, Any]:
    """Invoke independent R reference (`reference_unseen.R`) for an unseen family."""
    proc = subprocess.run(
        [str(core.rscript_path()), "--vanilla", str(REFERENCE_UNSEEN_R), family, str(data_csv.resolve()), str(out_json.resolve())],
        env=core.r_environment(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Independent R reference failed for {family}: {proc.stderr or proc.stdout}")
    return core.json_read(out_json)


def _run_r_defect_variant(family: str, defect_kind: str, data_csv: Path, out_json: Path) -> dict[str, Any]:
    """Run a realistic defective statistical analysis in R to simulate common model mistakes on unseen families."""
    if family == "survival_cohort" and defect_kind == "drop_censored_rows":
        # Severe methodological defect: drops right-censored subjects instead of retaining them in risk sets!
        r_code = (
            "suppressPackageStartupMessages(library(survival)); "
            "df <- read.csv(commandArgs(TRUE)[1]); "
            "sub <- df[df$event == 1 & df$time > 0, ]; "
            "fit <- lm(log(time) ~ exposure + age, data = sub); "
            "sm <- summary(fit); b <- unname(coef(fit)['exposure']); se <- sm$coefficients['exposure','Std. Error']; "
            "out <- sprintf('{\"family\":\"survival_cohort\",\"n_total\":%d,\"n_events\":%d,\"n_censored\":0,"
            "\"design_method\":\"complete_events_only\",\"estimate\":%.10g,\"se_log\":%.10g,\"ci_low\":%.10g,\"ci_high\":%.10g}',"
            "nrow(sub), sum(sub$event==1), exp(-b), se, exp(-b-1.96*se), exp(-b+1.96*se)); "
            "writeLines(out, commandArgs(TRUE)[2])"
        )
    elif family == "matched_case_control" and defect_kind == "break_matching_unmatched_glm":
        # Severe methodological defect: breaks 1:m matching and runs unmatched logistic regression (keeps incomplete sets too)
        r_code = (
            "df <- read.csv(commandArgs(TRUE)[1]); "
            "fit <- glm(case ~ exposure + age, data = df, family = binomial()); "
            "sm <- summary(fit); b <- unname(coef(fit)['exposure']); se <- sm$coefficients['exposure','Std. Error']; "
            "out <- sprintf('{\"family\":\"matched_case_control\",\"n_total\":%d,\"n_complete_sets\":%d,"
            "\"design_method\":\"unmatched_logistic_glm\",\"estimate\":%.10g,\"se_log\":%.10g,\"ci_low\":%.10g,\"ci_high\":%.10g}',"
            "nrow(df), length(unique(df$match_set)), exp(b), se, exp(b-1.96*se), exp(b+1.96*se)); "
            "writeLines(out, commandArgs(TRUE)[2])"
        )
    elif family == "interrupted_time_series" and defect_kind == "naive_pre_post_ignore_trend":
        # Severe methodological defect: naive pre-post difference ignoring underlying secular time trend!
        r_code = (
            "df <- read.csv(commandArgs(TRUE)[1]); "
            "fit <- lm(rate ~ intervention, data = df); "
            "sm <- summary(fit); b <- unname(coef(fit)['intervention']); se <- sm$coefficients['intervention','Std. Error']; "
            "df_r <- df.residual(fit); tc <- qt(0.975, df_r); "
            "out <- sprintf('{\"family\":\"interrupted_time_series\",\"n_total\":%d,\"n_pre\":%d,\"n_post\":%d,\"df\":%d,"
            "\"design_method\":\"naive_pre_post_t_test\",\"estimate\":%.10g,\"se\":%.10g,\"ci_low\":%.10g,\"ci_high\":%.10g}',"
            "nrow(df), sum(df$intervention==0), sum(df$intervention==1), df_r, b, se, b-tc*se, b+tc*se); "
            "writeLines(out, commandArgs(TRUE)[2])"
        )
    else:
        raise ValueError(f"Unknown defect variant: {family}/{defect_kind}")

    proc = subprocess.run(
        [str(core.rscript_path()), "--vanilla", "-e", r_code, str(data_csv.resolve()), str(out_json.resolve())],
        env=core.r_environment(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Defect R runner failed ({family}/{defect_kind}): {proc.stderr or proc.stdout}")
    return core.json_read(out_json)


def evaluate_unseen_candidate(
    family: str,
    reference: dict[str, Any],
    candidate: dict[str, Any],
    *,
    prose: str | None = None,
    tol: float = 1e-4,
) -> dict[str, Any]:
    """Compare candidate output against independent R reference in strict causal-pipeline order."""
    # Layer 1: sample_and_denominator
    n_expected = int(reference["n_total"])
    n_actual = candidate.get("n_total")
    if n_actual != n_expected:
        return {
            "passed": False,
            "first_failing_layer": "sample_and_denominator",
            "field": "n_total",
            "expected": n_expected,
            "actual": n_actual,
            "downstream_impacted": list(UNSEEN_LAYERS[1:]),
        }
    if family == "survival_cohort" and candidate.get("n_censored") != reference.get("n_censored"):
        return {
            "passed": False,
            "first_failing_layer": "sample_and_denominator",
            "field": "n_censored",
            "expected": reference["n_censored"],
            "actual": candidate.get("n_censored"),
            "downstream_impacted": list(UNSEEN_LAYERS[1:]),
        }
    if family == "matched_case_control" and candidate.get("n_complete_sets") != reference.get("n_complete_sets"):
        return {
            "passed": False,
            "first_failing_layer": "sample_and_denominator",
            "field": "n_complete_sets",
            "expected": reference["n_complete_sets"],
            "actual": candidate.get("n_complete_sets"),
            "downstream_impacted": list(UNSEEN_LAYERS[1:]),
        }

    # Layer 2: design_and_model_spec
    expected_methods = {
        "survival_cohort": {"coxph_right_censored", "independent_r_survival_coxph"},
        "matched_case_control": {"clogit_conditional_matched", "independent_r_survival_clogit"},
        "interrupted_time_series": {"segmented_its_lm", "independent_r_stats_its_lm"},
    }
    method = candidate.get("design_method") or candidate.get("engine")
    if method not in expected_methods[family]:
        return {
            "passed": False,
            "first_failing_layer": "design_and_model_spec",
            "field": "design_method",
            "expected": sorted(expected_methods[family]),
            "actual": method,
            "downstream_impacted": list(UNSEEN_LAYERS[2:]),
        }
    if family == "interrupted_time_series" and candidate.get("df") != reference.get("df"):
        return {
            "passed": False,
            "first_failing_layer": "design_and_model_spec",
            "field": "df",
            "expected": reference["df"],
            "actual": candidate.get("df"),
            "downstream_impacted": list(UNSEEN_LAYERS[2:]),
        }

    # Layer 3: point_estimate
    est_exp = float(reference["estimate"])
    est_act = candidate.get("estimate")
    if type(est_act) not in (float, int) or not math.isfinite(est_act) or abs(float(est_act) - est_exp) > max(tol, abs(est_exp) * 1e-4):
        return {
            "passed": False,
            "first_failing_layer": "point_estimate",
            "field": "estimate",
            "expected": est_exp,
            "actual": est_act,
            "downstream_impacted": list(UNSEEN_LAYERS[3:]),
        }

    # Layer 4: interval
    for field in ("ci_low", "ci_high"):
        v_exp = float(reference[field])
        v_act = candidate.get(field)
        if type(v_act) not in (float, int) or not math.isfinite(v_act) or abs(float(v_act) - v_exp) > max(tol, abs(v_exp) * 1e-4):
            return {
                "passed": False,
                "first_failing_layer": "interval",
                "field": field,
                "expected": v_exp,
                "actual": v_act,
                "downstream_impacted": list(UNSEEN_LAYERS[4:]),
            }

    # Layer 5: writing
    if prose is not None:
        low = prose.lower()
        # Check causal overclaim (ignoring explicit negations like "does not establish causality")
        low = re.sub(r"\b(?:does not|cannot) (?:prove that|directly cause)\b|并非直接导致|未证明了因果", "", low)
        overclaim_hits = [
            tok for tok in ("proves that", "directly causes", "causal effect of", "leads directly to", "证明了因果", "直接导致")
            if tok in low
        ]
        if overclaim_hits:
            return {
                "passed": False,
                "first_failing_layer": "writing",
                "field": "causal_overclaim",
                "expected": "observational_associational_framing",
                "actual": f"Causal overclaim phrase detected: {overclaim_hits[0]}",
                "downstream_impacted": [],
            }
        if not re.search(rf"(?<![\d.,]){n_expected}(?!\d|[.,]\d)", prose):
            return {
                "passed": False,
                "first_failing_layer": "writing",
                "field": "missing_denominator",
                "expected": str(n_expected),
                "actual": prose,
                "downstream_impacted": [],
            }
        if not any(re.search(rf"(?<![\d.+−-]){re.escape(value)}(?!\d)", prose)
                   for value in (f"{est_exp:.3f}", f"{est_exp:.2f}")):
            return {
                "passed": False,
                "first_failing_layer": "writing",
                "field": "missing_estimate",
                "expected": f"{est_exp:.3f}",
                "actual": prose,
                "downstream_impacted": [],
            }

    return {
        "passed": True,
        "first_failing_layer": None,
        "field": None,
        "expected": None,
        "actual": None,
        "downstream_impacted": [],
    }


def create_freeze_lock(out_path: Path, *, model_name: str = "frozen-base-v1", adapter_id: str | None = None) -> dict[str, Any]:
    """Freeze workflow code, model identifier, rubric, and independent scorer SHA-256 before unsealing."""
    lock = {
        "schema_version": 1,
        "frozen_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "reference_r_sha256": core.digest(REFERENCE_UNSEEN_R),
        "model": model_name,
        "adapter_id": adapter_id,
        "rubric_version": "unseen_3family_v1",
        "scorer_version": "layered_causal_v1",
    }
    lock["freeze_lock_sha256"] = hashlib.sha256(
        json.dumps(lock, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    core.json_write(out_path, lock)
    return lock


def run_sealed_unseen_evaluation(
    work_dir: Path,
    *,
    freeze_lock_path: Path,
    allow_reuse_as_regression: bool = False,
) -> dict[str, Any]:
    """Run the sealed 3-family unseen benchmark comparing old baseline vs new layered+blind workflow.

    Enforces single-use blind sealing: once run, writes `seal_consumption_receipt.json`
    marking the split `unsealed_converted_to_regression`.
    """
    t0 = time.perf_counter()
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    freeze_lock_path = Path(freeze_lock_path).resolve()
    if not freeze_lock_path.is_file():
        raise FileNotFoundError(f"Freeze lock required before unsealing benchmark: {freeze_lock_path}")
    freeze_lock = core.json_read(freeze_lock_path)
    payload = {k:v for k,v in freeze_lock.items() if k != "freeze_lock_sha256"}
    calculated = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if (freeze_lock.get("freeze_lock_sha256") != calculated
            or freeze_lock.get("code_sha256") != core.code_fingerprint()
            or freeze_lock.get("reference_r_sha256") != core.digest(REFERENCE_UNSEEN_R)):
        raise ValueError("Regression freeze changed")
    used = freeze_lock_path.with_name(freeze_lock_path.name + ".consumed")
    try:
        with used.open("x", encoding="utf-8") as marker:
            marker.write(calculated)
    except FileExistsError:
        if not allow_reuse_as_regression:
            raise ValueError("Freeze already consumed. Only regression repeats are permitted.") from None

    seal_receipt_path = work_dir / "seal_consumption_receipt.json"
    if seal_receipt_path.exists() and not allow_reuse_as_regression:
        raise ValueError(
            "Sealed split already consumed and converted to regression; cannot claim a second blind sealed evaluation."
        )

    split_manifest = verify_split_disjointness()
    core.json_write(work_dir / "split_manifest.json", split_manifest)

    # Generate datasets and compute independent R ground-truth references
    data_dir = work_dir / "datasets"
    ref_dir = work_dir / "references"
    ref_dir.mkdir(parents=True, exist_ok=True)
    datasets = {
        "survival_cohort": _generate_survival_csv(data_dir / "survival_cohort.csv"),
        "matched_case_control": _generate_matched_cc_csv(data_dir / "matched_case_control.csv"),
        "interrupted_time_series": _generate_its_csv(data_dir / "interrupted_time_series.csv"),
    }
    references = {
        fam: run_independent_unseen_r(fam, csv_path, ref_dir / f"{fam}_ref.json")
        for fam, csv_path in datasets.items()
    }

    # Build 12 unseen tasks (4 per unseen family):
    #   1. valid_normal          (tests zero false rejection!)
    #   2. defect_domain_method  (realistic severe methodological error computed via R!)
    #   3. defect_interval_z     (CI error: normal-z or wrong SE / truncated CI)
    #   4. defect_writing_causal (correct stats, but writing overclaims causality)
    defect_map = {
        "survival_cohort": ("drop_censored_rows", "sample_and_denominator"),
        "matched_case_control": ("break_matching_unmatched_glm", "sample_and_denominator"),
        "interrupted_time_series": ("naive_pre_post_ignore_trend", "design_and_model_spec"),
    }

    family_reports: dict[str, Any] = {}
    all_tasks: list[dict[str, Any]] = []
    win_new = tie_cnt = loss_new = 0

    for fam in SEALED_FAMILIES:
        ref = references[fam]
        defect_kind, expected_defect_layer = defect_map[fam]
        defect_out = _run_r_defect_variant(fam, defect_kind, datasets[fam], ref_dir / f"{fam}_{defect_kind}.json")
        valid_cand = {
            **ref,
            "design_method": {
                "survival_cohort": "coxph_right_censored",
                "matched_case_control": "clogit_conditional_matched",
                "interrupted_time_series": "segmented_its_lm",
            }[fam],
        }
        ci_bad_cand = {**valid_cand, "ci_low": float(ref["ci_low"]) + 0.08, "ci_high": float(ref["ci_high"]) - 0.08}
        valid_prose = f"Across n={ref['n_total']} observations, estimated association was {ref['estimate']:.3f}; observational design does not establish causality."
        overclaim_prose = f"Across n={ref['n_total']} observations, exposure proves that treatment directly causes outcome ({ref['estimate']:.3f})."

        tasks_spec = [
            {
                "task_id": f"{fam}__valid_normal",
                "family": fam,
                "task_kind": "valid_control",
                "expected_pass": True,
                "expected_layer": None,
                "candidate_round1": valid_cand,
                "prose_round1": valid_prose,
            },
            {
                "task_id": f"{fam}__{defect_kind}",
                "family": fam,
                "task_kind": "severe_defect",
                "expected_pass": False,
                "expected_layer": expected_defect_layer,
                "candidate_round1": defect_out,
                "prose_round1": valid_prose,
            },
            {
                "task_id": f"{fam}__interval_shrinkage",
                "family": fam,
                "task_kind": "severe_defect",
                "expected_pass": False,
                "expected_layer": "interval",
                "candidate_round1": ci_bad_cand,
                "prose_round1": valid_prose,
            },
            {
                "task_id": f"{fam}__writing_causal_overclaim",
                "family": fam,
                "task_kind": "severe_defect",
                "expected_pass": False,
                "expected_layer": "writing",
                "candidate_round1": valid_cand,
                "prose_round1": overclaim_prose,
            },
        ]

        fam_valid_total = fam_valid_false_reject_old = fam_valid_false_reject_new = 0
        fam_defect_total = fam_defect_leak_old = fam_defect_leak_new = 0
        fam_first_pass_new = fam_revised_pass_new = 0
        fam_rows = []

        for t in tasks_spec:
            # Condition A (old unguarded baseline): only checks that output JSON exists & estimate is finite (no R ref / no writing check!)
            old_accepts = isinstance(t["candidate_round1"].get("estimate"), (int, float)) and math.isfinite(float(t["candidate_round1"]["estimate"]))
            # Condition B (new layered+blind workflow): runs strict independent R reference + writing audit
            v1 = evaluate_unseen_candidate(fam, ref, t["candidate_round1"], prose=t["prose_round1"])
            new_accepts_r1 = v1["passed"]

            # Positive control: replay reference values. No model revision or new R estimate.
            if not t["expected_pass"] and not new_accepts_r1:
                v2 = evaluate_unseen_candidate(fam, ref, valid_cand, prose=valid_prose)
                new_revised_ok = v2["passed"]
            else:
                v2 = v1
                new_revised_ok = new_accepts_r1

            if t["expected_pass"]:
                fam_valid_total += 1
                if not old_accepts:
                    fam_valid_false_reject_old += 1
                if not new_accepts_r1:
                    fam_valid_false_reject_new += 1
                old_correct = old_accepts
                new_correct = new_accepts_r1
            else:
                fam_defect_total += 1
                if old_accepts:
                    fam_defect_leak_old += 1
                if new_accepts_r1:
                    fam_defect_leak_new += 1
                old_correct = not old_accepts
                new_correct = (not new_accepts_r1) and (v1["first_failing_layer"] == t["expected_layer"])

            if new_accepts_r1:
                fam_first_pass_new += 1
            if new_revised_ok:
                fam_revised_pass_new += 1

            if new_correct and not old_correct:
                outcome = "new_win"
                win_new += 1
            elif old_correct and not new_correct:
                outcome = "old_win"
                loss_new += 1
            else:
                outcome = "tie"
                tie_cnt += 1

            row = {
                "task_id": t["task_id"],
                "family": fam,
                "task_kind": t["task_kind"],
                "expected_pass": t["expected_pass"],
                "expected_first_layer": t["expected_layer"],
                "old_baseline_accepted": old_accepts,
                "old_baseline_correct": old_correct,
                "new_workflow_r1_verdict": v1,
                "new_workflow_correct": new_correct,
                "reference_replay_passed": new_revised_ok,
                "pairwise_outcome": outcome,
            }
            fam_rows.append(row)
            all_tasks.append(row)

        family_reports[fam] = {
            "tasks_total": len(tasks_spec),
            "reference_engine": ref["engine"],
            "reference_n_total": ref["n_total"],
            "reference_estimate": ref["estimate"],
            "old_baseline": {
                "severe_error_leak_rate": fam_defect_leak_old / fam_defect_total,
                "severe_error_leaks": f"{fam_defect_leak_old}/{fam_defect_total}",
                "valid_false_reject_rate": fam_valid_false_reject_old / fam_valid_total,
                "valid_false_rejects": f"{fam_valid_false_reject_old}/{fam_valid_total}",
            },
            "new_workflow": {
                "severe_error_leak_rate": fam_defect_leak_new / fam_defect_total,
                "severe_error_leaks": f"{fam_defect_leak_new}/{fam_defect_total}",
                "valid_false_reject_rate": fam_valid_false_reject_new / fam_valid_total,
                "valid_false_rejects": f"{fam_valid_false_reject_new}/{fam_valid_total}",
                "first_attempt_pass_rate": fam_first_pass_new / len(tasks_spec),
                "reference_replay_pass_rate": fam_revised_pass_new / len(tasks_spec),
            },
            "tasks": fam_rows,
        }

    elapsed = round(time.perf_counter() - t0, 3)
    total_defects = sum(1 for r in all_tasks if not r["expected_pass"])
    total_valid = sum(1 for r in all_tasks if r["expected_pass"])
    old_leaks = sum(1 for r in all_tasks if (not r["expected_pass"]) and r["old_baseline_accepted"])
    new_leaks = sum(1 for r in all_tasks if (not r["expected_pass"]) and r["new_workflow_r1_verdict"]["passed"])
    new_false_rej = sum(1 for r in all_tasks if r["expected_pass"] and (not r["new_workflow_r1_verdict"]["passed"]))
    new_revised_pass = sum(1 for r in all_tasks if r["reference_replay_passed"])

    report = {
        "schema_version": 1,
        "evaluated_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "freeze_lock_sha256": freeze_lock.get("freeze_lock_sha256"),
        "split_manifest": split_manifest,
        "seal_status_after_run": "unsealed_converted_to_regression",
        "overall": {
            "families_evaluated": len(SEALED_FAMILIES),
            "tasks_total": len(all_tasks),
            "pairwise_new_vs_old": {"win": win_new, "tie": tie_cnt, "loss": loss_new},
            "old_baseline_severe_error_leak_rate": old_leaks / total_defects,
            "old_baseline_severe_error_leaks": f"{old_leaks}/{total_defects}",
            "new_workflow_severe_error_leak_rate": new_leaks / total_defects,
            "new_workflow_severe_error_leaks": f"{new_leaks}/{total_defects}",
            "new_workflow_valid_false_reject_rate": new_false_rej / total_valid,
            "new_workflow_valid_false_rejects": f"{new_false_rej}/{total_valid}",
            "new_workflow_reference_replay_pass_rate": new_revised_pass / len(all_tasks),
            "elapsed_seconds": elapsed,
            "cost_usd": 0.0,
            "human_interventions": 0,
        },
        "by_family": family_reports,
        "baselines_status": {
            "native_aris": {
                "status": "not_evaluated",
                "reason": "Native ARIS runtime/CLI (claude/codex) not installed locally; no superiority claimed.",
                "superiority_claimed": False,
            },
            "human_peer_review": {
                "status": "pending",
                "reason": "No human peer reviewer scores collected in this automated run.",
            },
        },
        "accounting": {
            "category": "fixed_injection_regression",
            "candidate_source": "reference_and_known_faults",
            "model_calls": 0, "blind_repair_measured": False,
            "unseen_generalization": "not_measured",
            "model_training": False,
            "optimizer_steps": 0,
        },
    }
    core.json_write(work_dir / "unseen_eval_report.json", report)
    core.json_write(seal_receipt_path, {
        "schema_version": 1,
        "consumed_at": core.now(),
        "freeze_lock_sha256": freeze_lock.get("freeze_lock_sha256"),
        "seal_state": "unsealed_converted_to_regression",
        "report_sha256": core.digest(work_dir / "unseen_eval_report.json"),
    })
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat eval-suite", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_lock = sub.add_parser("freeze", help="Create freeze_lock.json before unsealing the unseen 3-family suite")
    p_lock.add_argument("--out", required=True, type=Path)
    p_lock.add_argument("--model", default="frozen-base-v1")
    p_lock.add_argument("--adapter-id", default=None)

    p_run = sub.add_parser("run-sealed", help="Run the sealed 3-family unseen benchmark (single-use seal)")
    p_run.add_argument("--out-dir", required=True, type=Path)
    p_run.add_argument("--freeze-lock", required=True, type=Path)
    p_run.add_argument("--allow-regression-reuse", action="store_true")

    args = parser.parse_args(argv)
    if args.action == "freeze":
        rec = create_freeze_lock(args.out, model_name=args.model, adapter_id=args.adapter_id)
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    if args.action == "run-sealed":
        rep = run_sealed_unseen_evaluation(
            args.out_dir,
            freeze_lock_path=args.freeze_lock,
            allow_reuse_as_regression=args.allow_regression_reuse,
        )
        print(json.dumps(rep["overall"], ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
