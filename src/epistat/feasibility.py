"""Stage 3: Low-cost, data-grounded topic feasibility gate (no P-value screening)."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
import json
import math
from pathlib import Path
from typing import Any

from . import core, isolation

VALID_DECISIONS = ("proceed", "narrow", "supplement_evidence", "abandon")
VALID_TEMPORAL_MODES = (
    "cross_sectional_descriptive",
    "exposure_before_outcome",
    "longitudinal_followup",
)
CAUSAL_ESTIMAND_TERMS = (
    "causal effect",
    "causes ",
    "leads to",
    "reduces incidence",
    "prevents ",
    "因果效应",
    "导致",
)


def _is_missing(val: Any) -> bool:
    if val is None:
        return True
    s = str(val).strip()
    return s == "" or s.lower() in {"na", "nan", "null", "none", "."}


def _parse_float(val: Any) -> float | None:
    if _is_missing(val):
        return None
    try:
        parsed = float(str(val).strip())
        return parsed if math.isfinite(parsed) else None
    except ValueError:
        return None


def _parse_date(val: Any) -> date | None:
    if _is_missing(val):
        return None
    s = str(val).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _read_csv_rows(data_path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with data_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        rows = list(reader)
    return headers, rows


def check_topic_feasibility(
    proposal: dict[str, Any],
    data_path: Path,
    *,
    dictionary_path: Path | None = None,
) -> dict[str, Any]:
    """Audit a candidate research proposal against an actual CSV dataset and dictionary.

    Checks variable definitions, measurement timing / temporal ordering, non-missing
    intersection sample size, and complex sampling design metadata WITHOUT running
    exposure-outcome P-value screening. Valid topics whose expected effect may be
    near zero (`null_effect_plausible: true`) are explicitly eligible to `proceed`.
    """
    data_path = Path(data_path).resolve()
    if not data_path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {data_path}")
    headers, rows = _read_csv_rows(data_path)
    header_set = set(headers)

    dictionary: dict[str, Any] = {}
    dict_sha256: str | None = None
    if dictionary_path is not None:
        dpath = Path(dictionary_path).resolve()
        if not dpath.is_file():
            raise FileNotFoundError(f"Dictionary file not found: {dpath}")
        dictionary = core.json_read(dpath)
        dict_sha256 = core.digest(dpath)
    dict_vars = set(dictionary.get("variables", dictionary).keys()) if isinstance(dictionary, dict) else set()

    proposal_id = str(proposal.get("proposal_id") or "unnamed-proposal")
    question = str(proposal.get("public_health_question") or "").strip()
    target_pop = str(proposal.get("target_population") or "").strip()
    estimand = str(proposal.get("estimand") or "").strip()
    temporal_req = str(proposal.get("temporal_order_requirement") or "cross_sectional_descriptive")
    null_plausible = bool(proposal.get("null_effect_plausible", False))
    use_p_screen = bool(proposal.get("use_p_value_screen", False))
    min_n = int(proposal.get("min_intersection_n", 50))
    min_outcome_events = int(proposal.get("min_outcome_events", 10))

    exposure_field = proposal.get("exposure_field")
    outcome_field = proposal.get("outcome_field")
    covariate_fields = list(proposal.get("covariate_fields") or [])
    time_fields = dict(proposal.get("time_fields") or {})
    sampling_design = dict(proposal.get("sampling_design") or {})
    stop_conditions = list(proposal.get("stop_conditions") or [])
    alt_explanations = list(proposal.get("alternative_explanations") or [])

    findings: list[dict[str, Any]] = []
    blockers: list[str] = []
    narrow_reasons: list[str] = []
    supplement_reasons: list[str] = []

    # 1. Anti-P-hacking guard: topic selection MUST NOT depend on outcome-exposure P-values
    if use_p_screen or any(
        tok in json.dumps(proposal, ensure_ascii=False).lower()
        for tok in ("p < 0.05", "p<0.05", "significant_only", "screen_by_p_value")
    ):
        blockers.append("p_value_screening_forbidden")
        findings.append({
            "check": "anti_p_hacking",
            "status": "fail",
            "detail": "Topic feasibility gate forbids screening candidate questions by exposure-outcome P-values.",
        })

    # 2. Protocol completeness (target population, estimand, stop conditions, alternative explanations)
    missing_protocol_items = [
        k for k, v in (
            ("public_health_question", question),
            ("target_population", target_pop),
            ("estimand", estimand),
            ("stop_conditions", stop_conditions),
            ("alternative_explanations", alt_explanations),
        )
        if not v
    ]
    if missing_protocol_items:
        supplement_reasons.append(f"incomplete_protocol_fields:{','.join(missing_protocol_items)}")
        findings.append({
            "check": "protocol_specification",
            "status": "warn",
            "missing": missing_protocol_items,
            "detail": f"Missing protocol specification items: {', '.join(missing_protocol_items)}",
        })
    else:
        findings.append({"check": "protocol_specification", "status": "pass", "detail": "All protocol items specified."})

    # 3. Required variable presence in CSV and dictionary
    core_required: list[tuple[str, str]] = []
    if exposure_field:
        core_required.append(("exposure", str(exposure_field)))
    else:
        blockers.append("missing_exposure_specification")
    if outcome_field:
        core_required.append(("outcome", str(outcome_field)))
    else:
        blockers.append("missing_outcome_specification")

    missing_core_cols: list[str] = []
    missing_cov_cols: list[str] = []
    missing_dict_defs: list[str] = []

    for role_name, col in core_required:
        if col not in header_set:
            missing_core_cols.append(f"{role_name}:{col}")
        elif dict_vars and col not in dict_vars:
            missing_dict_defs.append(col)

    for col in covariate_fields:
        if col not in header_set:
            missing_cov_cols.append(col)
        elif dict_vars and col not in dict_vars:
            missing_dict_defs.append(col)

    if missing_core_cols:
        blockers.append(f"missing_core_columns:{','.join(missing_core_cols)}")
        findings.append({
            "check": "core_columns",
            "status": "fail",
            "missing": missing_core_cols,
            "detail": f"Core analysis column(s) absent from dataset: {', '.join(missing_core_cols)}",
        })
    else:
        findings.append({"check": "core_columns", "status": "pass", "detail": "Core exposure and outcome columns present."})

    if missing_cov_cols:
        narrow_reasons.append(f"missing_covariate_columns:{','.join(missing_cov_cols)}")
        findings.append({
            "check": "covariate_columns",
            "status": "warn",
            "missing": missing_cov_cols,
            "detail": f"Covariate column(s) absent from dataset: {', '.join(missing_cov_cols)}",
        })

    if missing_dict_defs:
        supplement_reasons.append(f"undocumented_variables:{','.join(missing_dict_defs)}")
        findings.append({
            "check": "variable_dictionary",
            "status": "warn",
            "missing": missing_dict_defs,
            "detail": f"Variables present in CSV but missing definitions in dictionary: {', '.join(missing_dict_defs)}",
        })

    # 4. Measurement timing & temporal ordering audit
    timing_cols_required: list[str] = []
    temporal_valid_n: int | None = None
    if temporal_req not in VALID_TEMPORAL_MODES:
        blockers.append(f"invalid_temporal_mode:{temporal_req}")
    elif temporal_req == "cross_sectional_descriptive":
        if any(term in estimand.lower() for term in CAUSAL_ESTIMAND_TERMS):
            narrow_reasons.append("causal_estimand_on_cross_sectional_design")
            findings.append({
                "check": "temporal_order",
                "status": "warn",
                "detail": "Cross-sectional data cannot identify causal temporal effects; estimand must be narrowed to descriptive/associational.",
            })
        else:
            findings.append({
                "check": "temporal_order",
                "status": "pass",
                "detail": "Cross-sectional descriptive estimand aligns with measurement design.",
            })
    elif temporal_req == "exposure_before_outcome":
        exp_t = time_fields.get("exposure_time")
        out_t = time_fields.get("outcome_time")
        missing_t = [k for k, v in (("exposure_time", exp_t), ("outcome_time", out_t)) if not v or str(v) not in header_set]
        if missing_t:
            blockers.append(f"missing_temporal_columns:{','.join(missing_t)}")
            findings.append({
                "check": "temporal_order",
                "status": "fail",
                "missing": missing_t,
                "detail": f"Proposal requires exposure-before-outcome ordering, but timing column(s) are missing: {', '.join(missing_t)}",
            })
        else:
            timing_cols_required.extend([str(exp_t), str(out_t)])
            ordered_ok = 0
            comparable = 0
            for r in rows:
                d_exp = _parse_date(r.get(str(exp_t)))
                d_out = _parse_date(r.get(str(out_t)))
                if d_exp is not None and d_out is not None:
                    comparable += 1
                    if d_exp < d_out:
                        ordered_ok += 1
                else:
                    f_exp = _parse_float(r.get(str(exp_t)))
                    f_out = _parse_float(r.get(str(out_t)))
                    if f_exp is not None and f_out is not None:
                        comparable += 1
                        if f_exp < f_out:
                            ordered_ok += 1
            temporal_valid_n = ordered_ok
            if comparable == 0 or ordered_ok == 0:
                blockers.append("zero_temporally_ordered_records")
                findings.append({
                    "check": "temporal_order",
                    "status": "fail",
                    "comparable_n": comparable,
                    "ordered_n": ordered_ok,
                    "detail": "No records satisfy verified exposure_time < outcome_time.",
                })
            else:
                findings.append({
                    "check": "temporal_order",
                    "status": "pass",
                    "comparable_n": comparable,
                    "ordered_n": ordered_ok,
                    "detail": f"{ordered_ok}/{comparable} records satisfy exposure_time < outcome_time.",
                })
    elif temporal_req == "longitudinal_followup":
        fu_col = time_fields.get("followup_time")
        if not fu_col or str(fu_col) not in header_set:
            blockers.append(f"missing_followup_time_column:{fu_col or 'unspecified'}")
            findings.append({
                "check": "temporal_order",
                "status": "fail",
                "missing": [str(fu_col or "followup_time")],
                "detail": f"Longitudinal follow-up time column missing from dataset: {fu_col or 'unspecified'}",
            })
        else:
            timing_cols_required.append(str(fu_col))
            pos_fu = sum(1 for r in rows if (_parse_float(r.get(str(fu_col))) or 0.0) > 0.0)
            temporal_valid_n = pos_fu
            if pos_fu == 0:
                blockers.append("zero_positive_followup_records")
                findings.append({
                    "check": "temporal_order",
                    "status": "fail",
                    "positive_followup_n": pos_fu,
                    "detail": "Follow-up time column has zero positive follow-up observations.",
                })
            else:
                findings.append({
                    "check": "temporal_order",
                    "status": "pass",
                    "positive_followup_n": pos_fu,
                    "detail": f"{pos_fu} records have positive follow-up duration in '{fu_col}'.",
                })

    # 5. Sampling design audit (if declared)
    design_cols_required: list[str] = []
    design_summary: dict[str, Any] = {"declared": bool(sampling_design)}
    if sampling_design:
        missing_design = []
        for k in ("weight", "strata", "psu"):
            col = sampling_design.get(k)
            if col:
                if str(col) not in header_set:
                    missing_design.append(f"{k}:{col}")
                else:
                    design_cols_required.append(str(col))
        if missing_design:
            blockers.append(f"missing_design_columns:{','.join(missing_design)}")
            findings.append({
                "check": "sampling_design",
                "status": "fail",
                "missing": missing_design,
                "detail": f"Declared complex survey design column(s) absent: {', '.join(missing_design)}",
            })
        else:
            w_col = sampling_design.get("weight")
            s_col = sampling_design.get("strata")
            p_col = sampling_design.get("psu")
            if not all((w_col, s_col, p_col)):
                narrow_reasons.append("partial_survey_design:verify_weight_strata_psu")
            invalid_weights = sum(not _is_missing(r.get(str(w_col))) and _parse_float(r.get(str(w_col))) is None
                                  for r in rows) if w_col else 0
            if invalid_weights:
                blockers.append(f"invalid_survey_weights:{invalid_weights}")
            pos_w = sum(1 for r in rows if (_parse_float(r.get(str(w_col))) or 0.0) > 0.0) if w_col else len(rows)
            lonely_strata = []
            strata_count = 0
            if s_col and p_col:
                by_stratum: dict[str, set[str]] = {}
                for r in rows:
                    sv, pv = r.get(str(s_col)), r.get(str(p_col))
                    if not _is_missing(sv) and not _is_missing(pv):
                        if w_col and (_parse_float(r.get(str(w_col))) or 0.0) <= 0.0:
                            continue
                        by_stratum.setdefault(str(sv).strip(), set()).add(str(pv).strip())
                strata_count = len(by_stratum)
                lonely_strata = sorted(k for k, psus in by_stratum.items() if len(psus) < 2)
            design_summary.update({
                "positive_weight_n": pos_w,
                "strata_count": strata_count,
                "lonely_psu_strata": lonely_strata,
            })
            if pos_w == 0:
                blockers.append("zero_positive_survey_weights")
                findings.append({"check": "sampling_design", "status": "fail", "detail": "Zero records have positive survey weights."})
            elif not all((w_col, s_col, p_col)) or invalid_weights or not strata_count:
                if not strata_count and s_col and p_col:
                    blockers.append("no_usable_survey_strata")
                findings.append({"check": "sampling_design", "status": "incomplete",
                                 "detail": "Verify declared design components and finite survey weights."})
            elif lonely_strata:
                narrow_reasons.append(f"lonely_psu_strata:{len(lonely_strata)}")
                findings.append({
                    "check": "sampling_design",
                    "status": "warn",
                    "lonely_psu_strata": lonely_strata,
                    "detail": f"{len(lonely_strata)} strata contain <2 PSUs; verify lonely-PSU handling or narrow domain.",
                })
            else:
                findings.append({
                    "check": "sampling_design",
                    "status": "pass",
                    "detail": f"Survey design intact: {pos_w} positive-weight rows across {strata_count} strata (>=2 PSUs each).",
                })

    # 6. Non-missing intersection sample size & marginal variation (NO exposure-outcome association test!)
    present_core = [col for _, col in core_required if col in header_set]
    present_covs = [col for col in covariate_fields if col in header_set]
    intersection_cols = list(dict.fromkeys(present_core + present_covs + timing_cols_required + design_cols_required))

    per_field_nonmissing = {
        col: sum(1 for r in rows if not _is_missing(r.get(col)))
        for col in intersection_cols
    }
    intersection_rows: list[dict[str, str]] = []
    for r in rows:
        if any(_is_missing(r.get(col)) for col in intersection_cols):
            continue
        if sampling_design.get("weight") in header_set:
            if (_parse_float(r.get(str(sampling_design["weight"]))) or 0.0) <= 0.0:
                continue
        if temporal_req == "exposure_before_outcome" and len(timing_cols_required) == 2:
            et, ot = timing_cols_required
            de, do = _parse_date(r.get(et)), _parse_date(r.get(ot))
            if de is not None and do is not None:
                if not (de < do):
                    continue
            else:
                fe, fo = _parse_float(r.get(et)), _parse_float(r.get(ot))
                if fe is None or fo is None or not (fe < fo):
                    continue
        if temporal_req == "longitudinal_followup" and len(timing_cols_required) == 1:
            if (_parse_float(r.get(timing_cols_required[0])) or 0.0) <= 0.0:
                continue
        intersection_rows.append(r)

    n_total = len(rows)
    n_intersection = len(intersection_rows)

    exposure_levels: dict[str, int] = {}
    outcome_levels: dict[str, int] = {}
    if not missing_core_cols and exposure_field and outcome_field:
        for r in intersection_rows:
            ev = str(r[str(exposure_field)]).strip()
            ov = str(r[str(outcome_field)]).strip()
            exposure_levels[ev] = exposure_levels.get(ev, 0) + 1
            outcome_levels[ov] = outcome_levels.get(ov, 0) + 1
        if len(exposure_levels) < 2:
            blockers.append("degenerate_exposure_variation")
            findings.append({
                "check": "marginal_variation",
                "status": "fail",
                "detail": f"Exposure '{exposure_field}' has fewer than 2 distinct values in intersection sample.",
            })
        elif len(outcome_levels) < 2:
            blockers.append("degenerate_outcome_variation")
            findings.append({
                "check": "marginal_variation",
                "status": "fail",
                "detail": f"Outcome '{outcome_field}' has fewer than 2 distinct values in intersection sample.",
            })
        else:
            # For binary outcomes (2 distinct values), check minority class event count
            if len(outcome_levels) == 2 and min(outcome_levels.values()) < min_outcome_events:
                narrow_reasons.append(f"sparse_outcome_events:{min(outcome_levels.values())}<{min_outcome_events}")
                findings.append({
                    "check": "marginal_variation",
                    "status": "warn",
                    "outcome_counts": outcome_levels,
                    "detail": f"Binary outcome minority count ({min(outcome_levels.values())}) is below threshold ({min_outcome_events}).",
                })
            else:
                findings.append({
                    "check": "marginal_variation",
                    "status": "pass",
                    "exposure_unique_values": len(exposure_levels),
                    "outcome_unique_values": len(outcome_levels),
                    "detail": "Both exposure and outcome exhibit non-degenerate marginal variation (no P-value test performed).",
                })

    if n_intersection == 0 or n_intersection < max(1, int(min_n * 0.5)):
        blockers.append(f"insufficient_intersection_sample:{n_intersection}<{min_n}")
        findings.append({
            "check": "intersection_sample",
            "status": "fail",
            "n_total": n_total,
            "n_intersection": n_intersection,
            "min_required": min_n,
            "detail": f"Intersection complete-case sample size ({n_intersection}) is below viable floor ({max(1, int(min_n * 0.5))}).",
        })
    elif n_intersection < min_n:
        narrow_reasons.append(f"borderline_intersection_sample:{n_intersection}<{min_n}")
        findings.append({
            "check": "intersection_sample",
            "status": "warn",
            "n_total": n_total,
            "n_intersection": n_intersection,
            "min_required": min_n,
            "detail": f"Intersection sample size ({n_intersection}) is below target ({min_n}); consider narrowing covariates or scope.",
        })
    else:
        findings.append({
            "check": "intersection_sample",
            "status": "pass",
            "n_total": n_total,
            "n_intersection": n_intersection,
            "min_required": min_n,
            "detail": f"Intersection sample size ({n_intersection}/{n_total}) meets target ({min_n}).",
        })

    # 7. Final deterministic gate verdict
    if blockers:
        decision = "abandon"
    elif supplement_reasons:
        decision = "supplement_evidence"
    elif narrow_reasons:
        decision = "narrow"
    else:
        decision = "proceed"

    return {
        "schema_version": 1,
        "proposal_id": proposal_id,
        "evaluated_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "data_path": str(data_path),
        "data_sha256": core.digest(data_path),
        "dictionary_sha256": dict_sha256,
        "decision": decision,
        "p_value_screened": False,
        "null_effect_plausible": null_plausible,
        "null_effect_accepted": bool(null_plausible and decision == "proceed"),
        "sample_audit": {
            "n_total": n_total,
            "n_intersection": n_intersection,
            "min_intersection_n": min_n,
            "temporal_valid_n": temporal_valid_n,
            "per_field_nonmissing": per_field_nonmissing,
            "exposure_levels": exposure_levels,
            "outcome_levels": outcome_levels,
        },
        "sampling_design_audit": design_summary,
        "blockers": blockers,
        "narrow_reasons": narrow_reasons,
        "supplement_reasons": supplement_reasons,
        "findings": findings,
        "accounting": {
            "category": "workflow_feasibility_gate",
            "model_training": False,
            "optimizer_steps": 0,
        },
    }


def compare_proposal_pair(
    proposal_a: dict[str, Any],
    proposal_b: dict[str, Any],
    data_path: Path,
    *,
    dictionary_path: Path | None = None,
) -> dict[str, Any]:
    """Evaluate a look-alike pair of proposals on the same dataset to verify discrimination."""
    res_a = check_topic_feasibility(proposal_a, data_path, dictionary_path=dictionary_path)
    res_b = check_topic_feasibility(proposal_b, data_path, dictionary_path=dictionary_path)
    return {
        "schema_version": 1,
        "evaluated_at": core.now(),
        "data_sha256": res_a["data_sha256"],
        "p_value_screened": False,
        "pair": [res_a, res_b],
        "decisions": {
            res_a["proposal_id"]: res_a["decision"],
            res_b["proposal_id"]: res_b["decision"],
        },
        "distinguished_feasibility": res_a["decision"] != res_b["decision"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat topic-check", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_one = sub.add_parser("single", help="Run data-grounded feasibility audit on one proposal")
    p_one.add_argument("--proposal", required=True, type=Path)
    p_one.add_argument("--data", required=True, type=Path)
    p_one.add_argument("--dictionary", type=Path, default=None)
    p_one.add_argument("--out", type=Path, default=None)

    p_pair = sub.add_parser("pair", help="Run feasibility audit on a look-alike pair of proposals")
    p_pair.add_argument("--proposal-a", required=True, type=Path)
    p_pair.add_argument("--proposal-b", required=True, type=Path)
    p_pair.add_argument("--data", required=True, type=Path)
    p_pair.add_argument("--dictionary", type=Path, default=None)
    p_pair.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    proposals = [args.proposal] if args.action == "single" else [args.proposal_a, args.proposal_b]
    isolation.check_io(core.ROOT, args.data, args.dictionary, *proposals, output=args.out)
    if args.action == "single":
        res = check_topic_feasibility(core.json_read(args.proposal), args.data, dictionary_path=args.dictionary)
    else:
        res = compare_proposal_pair(
            core.json_read(args.proposal_a),
            core.json_read(args.proposal_b),
            args.data,
            dictionary_path=args.dictionary,
        )
    if args.out is not None:
        core.json_write(args.out, res)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
