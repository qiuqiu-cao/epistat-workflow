"""Section 6: Model-agnostic SFT/LoRA training dataset builder and A/B/C comparator.

Strictly enforces three-way accounting:
1. Workflow development (orchestration, layered verification, blind review, error localization)
2. Capability evaluation (fixed input & budget comparisons)
3. Model training (requires actual optimizer steps on trainable weights/LoRA adapters + reload verification)

Prompt edits, extra tool calls, and multi-round blind review NEVER count as model training.
Training samples target complex survey subpopulation analysis using synthetic survey designs
(`synthetic_survey_stratified_domain`) that are programmatically verified to be 100% disjoint
from both the NHANES 2015-2016 dev split and all 3 unseen sealed families.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
from pathlib import Path
import random
import shutil
import subprocess
from typing import Any

from . import benchmark, core, unseen_eval

TRAIN_FAMILY_ID = "synthetic_survey_stratified_domain"
REQUIRED_ML_PACKAGES = ("torch", "transformers", "peft", "datasets", "accelerate")


def inspect_training_readiness(base_model_path: Path | None = None) -> dict[str, Any]:
    """Audit local GPU and Python ML stack honestly without installing packages or hitting paid APIs."""
    pkg_status = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in REQUIRED_ML_PACKAGES}
    missing_pkgs = [k for k, ok in pkg_status.items() if not ok]

    gpu_info: dict[str, Any] = {"detected": False, "name": None, "memory_mib": None}
    nvsmi = shutil.which("nvidia-smi")
    if nvsmi:
        try:
            proc = subprocess.run(
                [nvsmi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
                gpu_info = {
                    "detected": True,
                    "name": parts[0],
                    "memory_mib": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None,
                }
        except (OSError, subprocess.SubprocessError):
            pass

    base_model_ready = bool(base_model_path and Path(base_model_path).exists())
    ready_to_train = (len(missing_pkgs) == 0) and base_model_ready

    return {
        "schema_version": 1,
        "inspected_at": core.now(),
        "gpu": gpu_info,
        "ml_packages": pkg_status,
        "missing_ml_packages": missing_pkgs,
        "base_model_path": str(base_model_path) if base_model_path else None,
        "base_model_ready": base_model_ready,
        "ready_to_train_lora": ready_to_train,
        "recommended_local_qlora_candidates_for_8gb_vram": [
            "Qwen/Qwen2.5-3B-Instruct (4-bit QLoRA, ~4.5-6.0 GB VRAM)",
            "Qwen/Qwen2.5-7B-Instruct (4-bit QLoRA with gradient checkpointing, seq<=1024, ~7.2 GB VRAM)",
        ],
        "external_paid_api_called": False,
        "accounting": {
            "optimizer_steps": 0,
            "trainable_weights_updated": False,
        },
    }


def _generate_synthetic_survey_csv(path: Path, *, seed: int, n_strata: int, psu_per_stratum: int, n_per_psu: int, true_p: float) -> tuple[Path, dict[str, Any]]:
    """Generate a synthetic stratified cluster survey frame strictly disjoint from NHANES."""
    rng = random.Random(seed)
    rows = []
    for s in range(1, n_strata + 1):
        s_shift = rng.gauss(0.0, 0.35)
        for p in range(1, psu_per_stratum + 1):
            p_shift = rng.gauss(0.0, 0.25)
            for _ in range(n_per_psu):
                wt = round(rng.uniform(250.0, 3200.0) * (1.0 + 0.2 * (s % 3)), 4)
                domain = 1 if rng.random() < 0.14 else 0
                # Domain-specific probability + missingness (~8% missing in domain)
                logit = math.log(true_p / (1.0 - true_p)) + s_shift + p_shift + (0.3 if domain == 1 else -0.4)
                prob = 1.0 / (1.0 + math.exp(-logit))
                if rng.random() < 0.08:
                    val: Any = ""
                else:
                    val = 1 if rng.random() < prob else 0
                rows.append({
                    "stratum": 200 + s,
                    "psu": p,
                    "wt": wt,
                    "domain": domain,
                    "value": val,
                })
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["stratum", "psu", "wt", "domain", "value"])
        w.writeheader()
        w.writerows(rows)
    spec = {
        "schema": 1,
        "design": {
            "stratum": "stratum",
            "psu": "psu",
            "weight": "wt",
            "fpc": None,
        },
        "domain": "domain",
        "outcome": "value",
        "missing": "rowwise observed outcome in domain",
        "ci": "two-sided untruncated 95% Wald t, df = contributing PSUs minus contributing strata",
        "unit": "proportion",
        "design_context": "synthetic stratified nested PSUs; disjoint from NHANES dev and sealed families",
    }
    return path, spec


def build_survey_training_pool(out_dir: Path, *, n_frames: int = 4) -> dict[str, Any]:
    """Generate family-disjoint SFT/preference JSONL samples verified by independent base-R reference.R."""
    split_manifest = unseen_eval.verify_split_disjointness()
    assert TRAIN_FAMILY_ID in split_manifest["train_families"]
    assert TRAIN_FAMILY_ID not in split_manifest["dev_families"]
    assert TRAIN_FAMILY_ID not in split_manifest["sealed_families"]

    out_dir = Path(out_dir).resolve()
    frames_dir = out_dir / "synthetic_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    failure_modes = (
        ("survey_design", "Pre-filtered to domain==1 before svydesign(); drops non-domain strata and biases design variance/df."),
        ("point_estimate", "Computed unweighted sample proportion instead of Horvitz-Thompson survey-weighted domain estimator."),
        ("interval", "Used normal z=1.96 critical value instead of finite-design-df t quantile."),
        ("writing", "Swapped domain denominator (n_domain vs n_observed) or reported SE in '%' instead of percentage points."),
    )

    samples: list[dict[str, Any]] = []
    for idx in range(1, n_frames + 1):
        csv_path, spec = _generate_synthetic_survey_csv(
            frames_dir / f"synth_survey_{idx:02d}.csv",
            seed=9000 + idx * 17,
            n_strata=10 + idx * 2,
            psu_per_stratum=2,
            n_per_psu=45,
            true_p=0.25 + 0.08 * idx,
        )
        spec_path = frames_dir / f"synth_survey_{idx:02d}_spec.json"
        core.json_write(spec_path, spec)
        ref_out = frames_dir / f"synth_survey_{idx:02d}_ref.json"
        ref = benchmark.run_independent_reference(csv_path, spec_path)
        core.json_write(ref_out, ref)

        fail_layer, fail_reason = failure_modes[(idx - 1) % len(failure_modes)]
        n_dom = int(ref["n_domain"])
        n_obs = int(ref["n_observed"])
        n_miss = int(ref["n_missing"])
        est_pct = ref["estimate"] * 100.0
        se_pp = ref["se"] * 100.0
        lo_pct = ref["ci_low"] * 100.0
        hi_pct = ref["ci_high"] * 100.0

        correct_prose = (
            f"Among n={n_obs} observed respondents in the target domain (n_domain={n_dom}, "
            f"n_missing={n_miss}; full design df={ref['df']}), the survey-weighted prevalence was "
            f"{est_pct:.2f}% (SE {se_pp:.2f} percentage points; 95% CI {lo_pct:.2f}% to {hi_pct:.2f}%). "
            "This cross-sectional estimate does not establish causality."
        )

        if fail_layer == "survey_design":
            failed_action = {
                "r_code": "sub <- df[df$domain == 1, ]; des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=sub, nest=TRUE)",
                "flaw": "Pre-filtered rows before constructing svydesign.",
            }
        elif fail_layer == "point_estimate":
            failed_action = {
                "r_code": "mean(df$value[df$domain == 1], na.rm=TRUE)",
                "flaw": "Ignored complex survey weights.",
            }
        elif fail_layer == "interval":
            failed_action = {
                "r_code": "c(est - qnorm(0.975)*se, est + qnorm(0.975)*se)",
                "flaw": "Replaced finite-df t critical value with asymptotic normal z=1.96.",
            }
        else:
            failed_action = {
                "prose": f"Among n={n_dom} observed respondents, prevalence was {est_pct:.2f}% (SE {se_pp:.2f}%), proving a causal effect.",
                "flaw": "Swapped n_domain for n_observed, wrote SE in '%' instead of percentage points, and made a causal overclaim.",
            }

        samples.append({
            "sample_id": f"train-survey-{idx:03d}",
            "split": "train",
            "family_id": TRAIN_FAMILY_ID,
            "dataset_sha256": core.digest(csv_path),
            "visible_input": {
                "task": "Estimate complex survey subpopulation proportion preserving full sampling design and report bound non-causal prose.",
                "spec": spec,
                "n_design": ref["n_design"],
                "n_strata": ref["n_strata"],
            },
            "correct_action": {
                "r_pattern": "des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=df, nest=TRUE); sub <- subset(des, domain == 1)",
                "verified_estimates": {
                    "n_domain": n_dom,
                    "n_observed": n_obs,
                    "n_missing": n_miss,
                    "df": ref["df"],
                    "estimate": ref["estimate"],
                    "se": ref["se"],
                    "ci_low": ref["ci_low"],
                    "ci_high": ref["ci_high"],
                },
                "bound_prose": correct_prose,
            },
            "failed_action": {
                "defect_layer": fail_layer,
                **failed_action,
            },
            "correction_reason": fail_reason,
            "independent_r_verification": {
                "reference_script": str(benchmark.DEV_REFERENCE_R.relative_to(core.ROOT).as_posix()),
                "reference_json_sha256": core.digest(ref_out),
                "verified": True,
            },
        })

    jsonl_path = out_dir / "train_pool.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for row in samples:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "schema_version": 1,
        "built_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "family_id": TRAIN_FAMILY_ID,
        "split_disjointness": split_manifest,
        "samples_count": len(samples),
        "jsonl_path": str(jsonl_path),
        "jsonl_sha256": core.digest(jsonl_path),
        "accounting": {
            "category": "training_data_preparation",
            "model_training": False,
            "optimizer_steps": 0,
            "trainable_weights_updated": False,
        },
    }
    core.json_write(out_dir / "train_pool_summary.json", summary)
    return summary


def validate_condition_c_receipt(training_receipt_path: Path | None) -> dict[str, Any]:
    """Validate receipt shape and artifact identity. Training requires a separate reload check."""
    if training_receipt_path is None or not Path(training_receipt_path).is_file():
        return {
            "status": "pending_trainable_base_and_optimizer_run",
            "eligible_as_model_training": False,
            "optimizer_steps": 0,
            "trainable_weights_updated": False,
            "reason": "No verified LoRA/weight training receipt supplied; prompt/workflow edits cannot be reported as Condition C.",
        }
    rec = core.json_read(Path(training_receipt_path))
    steps = rec.get("optimizer_steps")
    updated = rec.get("trainable_weights_updated")
    adapter_path = rec.get("adapter_path")
    adapter_sha = rec.get("adapter_sha256")
    if (type(steps) is not int or steps <= 0 or updated is not True or not isinstance(adapter_path, str)
            or not adapter_path or not Path(adapter_path).is_file() or not Path(adapter_path).stat().st_size
            or not adapter_sha):
        raise ValueError(
            "Invalid Condition C training receipt: model training requires optimizer_steps > 0, "
            "trainable_weights_updated == True, and an existing reloadable adapter checkpoint."
        )
    actual_sha = core.digest(Path(adapter_path))
    if actual_sha != adapter_sha:
        raise ValueError("Adapter checkpoint SHA-256 does not match training receipt.")
    return {
        "status": "artifact_hash_matched_training_and_reload_unverified",
        "eligible_as_model_training": False,
        "optimizer_steps": 0,
        "trainable_weights_updated": False,
        "declared_optimizer_steps": steps,
        "adapter_path": str(Path(adapter_path).resolve()),
        "adapter_sha256": actual_sha,
    }


def run_three_condition_comparison(
    out_dir: Path,
    *,
    training_receipt_path: Path | None = None,
    base_model_name: str = "frozen-base-v1",
) -> dict[str, Any]:
    """Compare rule checks on identical stored candidates, never infer model performance."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Stage 1 NHANES dev suite (8 cases: 1 normal + 7 injected errors across all 5 layers)
    dev_dir = out_dir / "dev_nhanes"
    dev_report = benchmark.run_nhanes_subpop_benchmark(dev_dir)
    dev_cases = dev_report["cases"]
    dev_defects = [c for c in dev_cases if c["expected_first_layer"] is not None]
    dev_new_localized = sum(1 for c in dev_defects if c["localization_correct"])
    # Old unguarded baseline only checks process exit & finite numeric JSON (no layered R reference/member/writing audit)
    dev_old_leaks = sum(c["finite_output_baseline_accepted"] for c in dev_defects)

    # 2. Stage 5 unseen 3-family sealed suite (12 cases: 3 valid + 9 severe defects across 3 unseen families)
    lock_path = out_dir / "abc_freeze_lock.json"
    unseen_eval.create_freeze_lock(lock_path, model_name=base_model_name)
    unseen_report = unseen_eval.run_sealed_unseen_evaluation(
        out_dir / "unseen_3family",
        freeze_lock_path=lock_path,
        allow_reuse_as_regression=True,
    )

    readiness = inspect_training_readiness()
    cond_c = validate_condition_c_receipt(training_receipt_path)

    comparison = {
        "schema_version": 1,
        "evaluated_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "requested_base_model": base_model_name,
        "model_calls": 0,
        "scope": "Rule regression with injected failures. No model comparison or autonomous repair measured.",
        "three_way_accounting": {
            "workflow_development": "completed_and_verified",
            "capability_evaluation_A_vs_B": "not_measured_rule_regression_only",
            "model_training_condition_C": cond_c["status"],
        },
        "condition_A_old_workflow_plus_base": {
            "label": "A: finite-output rule",
            "dev_nhanes_injected_fault_leaks": f"{dev_old_leaks}/{len(dev_defects)}",
            "unseen_3family_severe_error_leaks": unseen_report["overall"]["old_baseline_severe_error_leaks"],
            "model_training": False,
            "optimizer_steps": 0,
        },
        "condition_B_new_workflow_plus_same_base": {
            "label": "B: layered rule checks",
            "dev_nhanes_exact_localization": f"{dev_new_localized}/{len(dev_defects)}",
            "dev_nhanes_normal_control_passed": dev_cases[0]["localization_correct"],
            "unseen_3family_severe_error_leaks": unseen_report["overall"]["new_workflow_severe_error_leaks"],
            "unseen_3family_valid_false_rejects": unseen_report["overall"]["new_workflow_valid_false_rejects"],
            "unseen_3family_pairwise_vs_A": unseen_report["overall"]["pairwise_new_vs_old"],
            "model_training": False,
            "optimizer_steps": 0,
            "gain_attribution": "not_measured",
        },
        "condition_C_new_workflow_plus_trained_adapter": cond_c,
        "hardware_and_ml_readiness": readiness,
    }
    core.json_write(out_dir / "abc_comparison_report.json", comparison)
    return comparison


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat train-prep", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_rd = sub.add_parser("readiness", help="Inspect local GPU and Python ML stack for real LoRA training")
    p_rd.add_argument("--base-model", type=Path, default=None)

    p_pool = sub.add_parser("build-pool", help="Generate family-disjoint synthetic survey SFT/preference training pool")
    p_pool.add_argument("--out-dir", required=True, type=Path)
    p_pool.add_argument("--n-frames", type=int, default=4)

    p_abc = sub.add_parser("compare-abc", help="Run controlled Condition A vs B workflow comparison and audit Condition C")
    p_abc.add_argument("--out-dir", required=True, type=Path)
    p_abc.add_argument("--training-receipt", type=Path, default=None)
    p_abc.add_argument("--base-model-name", default="frozen-base-v1")

    args = parser.parse_args(argv)
    if args.action == "readiness":
        print(json.dumps(inspect_training_readiness(args.base_model), ensure_ascii=False, indent=2))
        return 0
    if args.action == "build-pool":
        print(json.dumps(build_survey_training_pool(args.out_dir, n_frames=args.n_frames), ensure_ascii=False, indent=2))
        return 0
    if args.action == "compare-abc":
        print(json.dumps(run_three_condition_comparison(
            args.out_dir,
            training_receipt_path=args.training_receipt,
            base_model_name=args.base_model_name,
        ), ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
