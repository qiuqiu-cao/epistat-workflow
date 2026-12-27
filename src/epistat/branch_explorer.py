"""Anti-P-hacking multi-branch sensitivity explorer & Pivot/Refine state machine.

Adapts AI-Scientist-v2 Tree Search, AutoResearchClaw Branch Exploration/Pivot-Refine,
and BLADE multi-path analysis strictly for epidemiology & biostatistics:
- NEVER selects the branch with the smallest P-value (`anti_p_hacking_lock=True`).
- Executes 1 pre-specified primary branch + N pre-specified sensitivity/fallback branches
  inside `r_sandbox` (with optional self-healing per branch).
- Evaluates directional concordance, 95% CI overlap, and magnitude stability across branches.
- Emits an auditable Pivot/Refine decision (`proceed`, `proceed_with_caveats`, `pivot_narrow`,
  or `abandon`) with mandatory caveats or protocol-amendment logs.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import json
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

from . import core, isolation, r_sandbox
from .model_runner import ModelRunner


@dataclass(frozen=True)
class BranchSpec:
    """One pre-specified analytic path (primary, sensitivity, or pre-specified narrowed fallback)."""

    branch_id: str
    role: str  # "primary" | "sensitivity" | "fallback_narrow"
    description: str
    task_prompt: str
    r_code: str | None = None  # Optional pre-written R script; if None, author_runner writes it!
    design_family: str | None = None
    scale: str = ""  # "ratio" (null=1.0, e.g. HR/OR) | "difference" (null=0.0) | "proportion"
    strict_stat_block: bool = True
    min_expected_n: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SUPPORT = {"OR": "ratio", "HR": "ratio", "RR": "ratio", "PR": "ratio",
           "IRR": "ratio", "RD": "difference", "MD": "difference",
           "BETA": "difference", "LOG_OR": "difference", "LOG_RR": "difference",
           "LOG_HR": "difference", "PROPORTION": "proportion"}
DIMENSIONS = ("measure", "population", "outcome", "contrast", "reference", "time_window", "unit", "adjustment")


def validate_ids(ids):
    seen = set()
    for value in ids:
        if not isinstance(value, str) or not re.fullmatch(r"[\w-][\w.-]{0,95}", value) or value.endswith("."):
            raise ValueError(f"Invalid branch_id: {value!r}")
        normal = unicodedata.normalize("NFKC", value).casefold()
        if normal in seen:
            raise ValueError(f"Duplicate branch_id: {value}")
        seen.add(normal)


def validate_branches(branches):
    validate_ids(b.branch_id for b in branches)
    if sum(b.role == "primary" for b in branches) != 1:
        raise ValueError("Exactly 1 branch must have role='primary'")
    for b in branches:
        if b.role not in {"primary", "sensitivity", "fallback_narrow"}:
            raise ValueError("Unknown branch role")
        if b.scale not in {"ratio", "difference", "proportion"}:
            raise ValueError(f"Explicit scale required for {b.branch_id}")
        if not isinstance(b.metadata, dict):
            raise ValueError("Invalid estimand metadata")
        measure = b.metadata.get("measure")
        if measure is not None and SUPPORT.get(measure) != b.scale:
            raise ValueError(f"Unknown or incompatible measure and scale for {b.branch_id}")


def validated_interval(row):
    r_sandbox.verify_output(row)
    out = row.get("output")
    scale = row.get("scale")
    if not isinstance(out, dict) or scale not in {"difference", "ratio", "proportion"}:
        raise ValueError("Missing branch output or scale")
    declared = row.get("metadata") or {}
    if out.get("scale", scale) != scale or any(
            key in declared and key in out and declared[key] != out[key] for key in DIMENSIONS):
        raise ValueError("Conflicting estimand")
    measure = declared.get("measure", out.get("measure"))
    if measure is not None and SUPPORT.get(measure) != scale:
        raise ValueError("Incompatible effect measure")
    values = [out.get(field) for field in ("estimate", "ci_low", "ci_high")]
    if any(type(v) not in (float, int) or not math.isfinite(v) for v in values):
        raise ValueError("Missing or nonfinite estimate or interval")
    point, low, high = values
    if (not low <= point <= high or low == high or (scale == "ratio" and low <= 0)
            or (scale == "proportion" and not 0 <= point <= 1)):
        raise ValueError("Invalid interval or scale")
    audit = r_sandbox.audit_statistical_health(out)
    if not audit["passed"]:
        raise ValueError("Inconsistent branch result: " + ", ".join(x["rule_id"] for x in audit["errors"]))
    return point, low, high


def selected_index(summary):
    rows = summary["branches"]
    validate_ids(b["branch_id"] for b in rows)
    if summary.get("decision") not in {"proceed", "proceed_with_caveats", "pivot_narrow"}:
        raise ValueError("No eligible analytic decision")
    role = "fallback_narrow" if summary["decision"] == "pivot_narrow" else "primary"
    for index, b in enumerate(rows):
        if b["branch_id"] == summary["selected_branch_id"]:
            if b.get("role") != role or b.get("passed") is not True:
                raise ValueError("Selected branch role or execution status mismatch")
            validated_interval(b)
            return index
    raise ValueError("Missing selected branch")


def comparison_key(row):
    metadata = row.get("metadata") or {}
    out = row.get("output") or {}
    key = []
    for field_name in DIMENSIONS:
        value = metadata.get(field_name)
        if not isinstance(value, str) or not value.strip() or out.get(field_name, value) != value:
            return None
        key.append(value.strip())
    return tuple(key) if SUPPORT.get(key[0]) == row.get("scale") else None


def _direction(estimate: float, scale: str) -> int:
    null_val = 1.0 if scale == "ratio" else 0.0
    if abs(estimate - null_val) < 1e-9:
        return 0
    return 1 if estimate > null_val else -1


def _ci_overlaps(a_lo: float, a_hi: float, b_lo: float, b_hi: float) -> bool:
    return max(a_lo, b_lo) <= min(a_hi, b_hi)


def compare_sensitivity(primary: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """Compare like scales and observed intervals only, including on checkpoint replay."""
    key = other["branch_id"]
    if not other.get("passed") or not isinstance(other.get("output"), dict):
        return {"branch_id": key, "status": "failed", "concordant": False,
                "detail": f"Sensitivity branch '{key}' failed ({other.get('status')})."}
    scale = primary.get("scale")
    incomplete = {"branch_id": key, "status": "not_comparable", "concordant": False,
                  "ci_overlaps_primary": None, "same_direction": None}
    if scale not in {"proportion", "ratio", "difference"} or other.get("scale") != scale:
        return {**incomplete, "detail": f"Sensitivity branch '{key}' lacks a comparable estimate scale."}

    contract = comparison_key(primary)
    if (not contract or contract != comparison_key(other) or primary.get("passed") is not True
            or primary.get("design_family") != other.get("design_family")):
        return {**incomplete, "detail": f"Missing or incompatible estimand for '{key}'. Check measure, population, "
                "outcome, contrast, reference, time window, adjustment and unit."}

    try:
        p_est, p_lo, p_hi = validated_interval(primary)
        s_est, s_lo, s_hi = validated_interval(other)
    except (ValueError, TypeError, OverflowError):
        return {**incomplete, "detail": f"Cannot compare '{key}' with the primary analysis without both valid intervals."}
    p_dir, s_dir = _direction(p_est, scale), _direction(s_est, scale)
    same = scale == "proportion" or p_dir == s_dir
    opposite = scale != "proportion" and p_dir * s_dir < 0
    overlap = _ci_overlaps(p_lo, p_hi, s_lo, s_hi)
    distance = abs(s_est - p_est)
    relative = distance / max(abs(p_est), 1e-6)
    return {"branch_id": key, "status": "ok", "primary_estimate": p_est, "sensitivity_estimate": s_est,
            "abs_diff": round(distance, 6) if math.isfinite(distance) else None,
            "rel_diff": round(relative, 4) if math.isfinite(relative) else None,
            "same_direction": same, "direction_reversed": opposite,
            "ci_overlaps_primary": overlap, "concordant": same and overlap}


def explore_branches(
    branches: list[BranchSpec],
    data_csv: Path,
    work_dir: Path,
    *,
    author_runner: ModelRunner | None = None,
    spec_json: Path | None = None,
    schema_preview: dict[str, Any] | None = None,
    memory_lessons: list[dict[str, Any]] | None = None,
    max_heal_rounds: int = 3,
    timeout: int = 60,
    select_by_min_pvalue: bool = False,
    parallel: bool = True,
) -> dict[str, Any]:
    """Execute primary + pre-specified sensitivity/fallback branches and compute robustness verdict."""
    if select_by_min_pvalue:
        raise ValueError(
            "Anti-P-hacking lock: selecting a winning epidemiology branch by minimum P-value is strictly forbidden."
        )
    if not branches:
        raise ValueError("At least one primary BranchSpec is required.")
    validate_branches(branches)

    work_dir = r_sandbox.trial_directory(work_dir, data_csv, spec_json)
    work_dir.mkdir(parents=True, exist_ok=True)
    if (work_dir / "branch_exploration_summary.json").exists():
        raise ValueError("Use a fresh work directory to preserve prior branch evidence")
    data_csv = Path(data_csv).resolve()

    def _run_one(b: BranchSpec) -> dict[str, Any]:
        b_dir = work_dir / f"branch_{b.branch_id}"
        b_dir.mkdir(parents=True, exist_ok=False)
        if b.r_code is not None:
            exec_res = r_sandbox.run_r_in_sandbox(
                b.r_code,
                data_csv,
                spec_json=spec_json,
                work_dir=b_dir / "exec",
                design_family=b.design_family,
                strict_stat_block=b.strict_stat_block,
                timeout=timeout,
                min_expected_n=b.min_expected_n,
            )
            passed = exec_res["status"] == "ok"
            return {
                "branch_id": b.branch_id,
                "role": b.role,
                "description": b.description,
                "scale": b.scale, "metadata": b.metadata, "design_family": b.design_family,
                "passed": passed,
                "rounds_attempted": 1,
                "recovered_via_self_heal": False,
                "status": exec_res["status"],
                "code_sha256": exec_res["code_sha256"],
                "output": exec_res["output"],
                "data_sha256": exec_res.get("data_sha256"),
                "integrity": exec_res.get("integrity"),
                "warnings": exec_res["health_audit"]["warnings"],
                "errors": exec_res["health_audit"]["errors"],
            }
        if author_runner is None:
            raise ValueError(f"Branch '{b.branch_id}' has no static r_code and no author_runner was provided.")
        trace = r_sandbox.run_r_self_heal_loop(
            author_runner,
            task_prompt=b.task_prompt,
            data_csv=data_csv,
            work_dir=b_dir,
            spec_json=spec_json,
            schema_preview=schema_preview,
            memory_lessons=memory_lessons,
            design_family=b.design_family,
            strict_stat_block=b.strict_stat_block,
            max_heal_rounds=max_heal_rounds,
            timeout=timeout,
            min_expected_n=b.min_expected_n,
        )
        return {
            "branch_id": b.branch_id,
            "role": b.role,
            "description": b.description,
            "scale": b.scale, "metadata": b.metadata, "design_family": b.design_family,
            "passed": trace["passed"],
            "rounds_attempted": trace["rounds_attempted"],
            "recovered_via_self_heal": trace["recovered_via_self_heal"],
            "status": trace["final_status"],
            "code_sha256": trace["final_code_sha256"],
            "output": trace["final_output"],
            "data_sha256": core.digest(data_csv),
            "integrity": trace["final_integrity"],
            "warnings": trace["final_warnings"],
            "errors": trace["attempts"][-1]["errors"] if trace["attempts"] else [],
        }

    # Execute independent R branches in parallel when all branches have static r_code (2-3x faster!)
    if parallel and len(branches) > 1 and all(b.r_code is not None for b in branches):
        with ThreadPoolExecutor(max_workers=min(4, len(branches))) as pool:
            results = list(pool.map(_run_one, branches))
    else:
        results = [_run_one(b) for b in branches]

    for row in results:
        if not row["passed"]:
            continue
        try:
            validated_interval(row)
        except (ValueError, TypeError, OverflowError):
            row.update(passed=False, status="estimand_mismatch")
            row["errors"].append({"rule_id": "estimand_mismatch", "message": "Check declared target and output scale."})
    primary_res = next(r for r in results if r["role"] == "primary")
    sensitivity_res = [r for r in results if r["role"] == "sensitivity"]
    fallback_res = [r for r in results if r["role"] == "fallback_narrow"]

    comparisons: list[dict[str, Any]] = []
    caveats: list[str] = []
    protocol_amendment: dict[str, Any] | None = None
    selected_branch_id: str | None = None

    if primary_res["passed"] and isinstance(primary_res["output"], dict):
        selected_branch_id = primary_res["branch_id"]
        if not comparison_key(primary_res):
            caveats.append("Selected estimand incomplete. Verify comparison metadata before interpretation.")
        if primary_res["warnings"]:
            for w in primary_res["warnings"]:
                caveats.append(f"Primary branch warning ({w['rule_id']}): {w['message']}")

        for s in sensitivity_res:
            for warning in s.get("warnings") or []:
                caveats.append(f"Sensitivity {s['branch_id']} ({warning['rule_id']}): {warning['message']}")
            comparison = compare_sensitivity(primary_res, s)
            comparisons.append(comparison)
            key = s["branch_id"]
            if comparison["status"] != "ok":
                caveats.append(comparison["detail"])
            elif comparison["direction_reversed"]:
                caveats.append(f"Sensitivity branch '{key}' reversed effect direction vs primary.")
            elif not comparison["same_direction"]:
                caveats.append(f"One estimate in the comparison with '{key}' was at the null.")
            elif not comparison["ci_overlaps_primary"]:
                caveats.append(f"Sensitivity branch '{key}' interval does not overlap the primary interval.")

        decision = "proceed_with_caveats" if caveats else "proceed"
    else:
        # Primary failed: check if any pre-specified narrowed fallback succeeded
        passing_fallbacks = [fb for fb in fallback_res if fb["passed"]]
        if passing_fallbacks:
            chosen = passing_fallbacks[0]
            selected_branch_id = chosen["branch_id"]
            decision = "pivot_narrow"
            protocol_amendment = {
                "amended": True,
                "original_primary_branch": primary_res["branch_id"],
                "original_primary_failure": primary_res["status"],
                "original_primary_errors": primary_res["errors"],
                "pivoted_to_branch": chosen["branch_id"],
                "justification": (
                    f"Pre-specified primary branch failed ({primary_res['status']}); "
                    f"pivoted transparently to pre-specified narrowed fallback '{chosen['branch_id']}' without P-value selection."
                ),
            }
            caveats.append(protocol_amendment["justification"])
            for warning in chosen.get("warnings") or []:
                caveats.append(f"Fallback {chosen['branch_id']} ({warning['rule_id']}): {warning['message']}")
        else:
            decision = "abandon"
            caveats.append(
                f"Primary branch '{primary_res['branch_id']}' failed ({primary_res['status']}) and no pre-specified fallback branch passed."
            )

    summary = {
        "schema_version": 1,
        "recorded_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "data_sha256": core.digest(data_csv),
        "anti_p_hacking_lock": True,
        "selected_by_pvalue": False,
        "decision": decision,
        "selected_branch_id": selected_branch_id,
        "branches_total": len(results),
        "branches_passed": sum(1 for r in results if r["passed"]),
        "primary_passed": primary_res["passed"],
        "sensitivity_comparisons": comparisons,
        "protocol_amendment": protocol_amendment,
        "mandatory_manuscript_caveats": caveats,
        "branches": results,
    }
    core.json_write(work_dir / "branch_exploration_summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    """Zero-API-key native CLI for parallel multi-branch R execution, robustness check, and forest plot."""
    parser = argparse.ArgumentParser(prog="epistat branch-explore", description=__doc__)
    parser.add_argument("--data", required=True, type=Path, help="Read-only input CSV dataset")
    parser.add_argument("--out-dir", required=True, type=Path, help="Output directory for branch traces & forest plot")
    parser.add_argument("--spec", type=Path, default=None, help="Optional JSON spec listing branches")
    parser.add_argument("--primary", type=Path, default=None, help="Primary R script path (zero-JSON shorthand)")
    parser.add_argument("--sens", action="append", default=[], type=Path, help="Pre-specified sensitivity R script (repeatable)")
    parser.add_argument("--fallback", action="append", default=[], type=Path, help="Pre-specified narrowed fallback R script (repeatable)")
    parser.add_argument("--family", default=None, help="Epidemiological family (e.g., survey_subpopulation, survival_cohort)")
    parser.add_argument("--scale", choices=("ratio", "difference", "proportion"), default=None)
    parser.add_argument("--estimand", type=Path, help="Shared JSON comparison dimensions for shorthand branches")
    parser.add_argument("--plot-title", default="Primary and Pre-Specified Sensitivity Estimates")
    parser.add_argument("--x-label", default="Estimate (95% CI)")
    parser.add_argument("--null-value", type=float, default=None)
    parser.add_argument("--no-plot", action="store_true", help="Skip 300-DPI sensitivity forest plot generation")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)

    isolation.check_io(core.ROOT, args.data, args.spec, args.estimand, args.primary, *args.sens,
                       *args.fallback, output=args.out_dir)
    shared = core.json_read(args.estimand) if args.estimand else {}
    branches: list[BranchSpec] = []
    if args.spec is not None:
        raw_spec = core.json_read(args.spec)
        raw_list = raw_spec["branches"] if isinstance(raw_spec, dict) else raw_spec
        scripts = [item["r_script"] for item in raw_list if item.get("r_script")]
        isolation.check_io(core.ROOT, args.data, args.spec, *scripts, output=args.out_dir)
        for item in raw_list:
            code = item.get("r_code")
            if code is None and item.get("r_script"):
                code = Path(item["r_script"]).read_text(encoding="utf-8-sig")
            branches.append(BranchSpec(
                branch_id=item["branch_id"],
                role=item["role"],
                description=item.get("description", item["branch_id"]),
                task_prompt=item.get("task_prompt", item["branch_id"]),
                r_code=code,
                design_family=item.get("design_family", args.family),
                scale=item.get("scale", args.scale),
                metadata=item.get("metadata", shared),
                strict_stat_block=bool(item.get("strict_stat_block", True)),
                min_expected_n=int(item.get("min_expected_n", 1)),
            ))
    else:
        if args.primary is None:
            raise ValueError("Provide either --spec branches.json or --primary <script.R>")
        branches.append(BranchSpec(
            branch_id=args.primary.stem,
            role="primary",
            description=f"Primary script ({args.primary.name})",
            task_prompt=args.primary.stem,
            r_code=args.primary.read_text(encoding="utf-8-sig"),
            design_family=args.family,
            scale=args.scale, metadata=shared,
        ))
        for sp in args.sens:
            branches.append(BranchSpec(
                branch_id=sp.stem,
                role="sensitivity",
                description=f"Sensitivity script ({sp.name})",
                task_prompt=sp.stem,
                r_code=sp.read_text(encoding="utf-8-sig"),
                design_family=args.family,
                scale=args.scale, metadata=shared,
            ))
        for fp in args.fallback:
            branches.append(BranchSpec(
                branch_id=fp.stem,
                role="fallback_narrow",
                description=f"Fallback script ({fp.name})",
                task_prompt=fp.stem,
                r_code=fp.read_text(encoding="utf-8-sig"),
                design_family=args.family,
                scale=args.scale, metadata=shared,
            ))

    summary = explore_branches(branches, args.data, args.out_dir, timeout=args.timeout, parallel=True)
    if not args.no_plot and summary["selected_branch_id"] is not None:
        from . import visual_qa

        fig_path = Path(args.out_dir).resolve() / "sensitivity_forest.png"
        plot_rec = visual_qa.render_sensitivity_forest_plot(
            summary,
            fig_path,
            title=args.plot_title,
            x_label=args.x_label,
            null_value=args.null_value,
        )
        qa_rec = visual_qa.audit_figure_programmatic(fig_path)
        summary["figure"] = plot_rec
        summary["visual_qa_programmatic"] = qa_rec
        core.json_write(Path(args.out_dir).resolve() / "branch_exploration_summary.json", summary)

    print(json.dumps({
        "decision": summary["decision"],
        "selected_branch_id": summary["selected_branch_id"],
        "branches_passed": summary["branches_passed"],
        "branches_total": summary["branches_total"],
        "anti_p_hacking_lock": summary["anti_p_hacking_lock"],
        "sensitivity_comparisons": summary["sensitivity_comparisons"],
        "mandatory_manuscript_caveats": summary["mandatory_manuscript_caveats"],
        "figure_path": (summary.get("figure") or {}).get("png_path"),
        "visual_qa_passed": (summary.get("visual_qa_programmatic") or {}).get("passed"),
    }, ensure_ascii=False, indent=2))
    return 0 if summary["decision"] != "abandon" else 2


if __name__ == "__main__":
    raise SystemExit(main())
