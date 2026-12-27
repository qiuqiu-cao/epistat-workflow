"""Stage 3 regression tests: data-grounded topic feasibility gate without P-value screening."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from epistat import benchmark, core, feasibility


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    return path


def test_lookalike_pair_on_real_nhanes_distinguishes_missing_timing_and_accepts_null_effect(tmp_path: Path) -> None:
    dict_path = tmp_path / "nhanes_dict.json"
    core.json_write(dict_path, {
        "variables": {
            "stratum": "Masked variance pseudo-stratum (SDMVSTRA)",
            "psu": "Masked variance pseudo-PSU (SDMVPSU)",
            "wt": "Full sample 2-year MEC exam weight (WTMEC2YR)",
            "domain": "Subpopulation indicator (women aged 75-79 = 1)",
            "value": "Measured BMI >= 30 indicator (1=yes, 0=no)",
        }
    })

    # Proposal A: looks scientifically plausible on paper, but asks for longitudinal incident follow-up missing in NHANES CSV
    proposal_unfeasible = {
        "proposal_id": "nhanes-longitudinal-incident-obesity",
        "public_health_question": "Does subpopulation membership predict 5-year incident obesity onset?",
        "target_population": "US civilian non-institutionalized adults in NHANES 2015-2016 MEC frame",
        "estimand": "5-year incident obesity risk difference comparing domain=1 vs domain=0",
        "exposure_field": "domain",
        "outcome_field": "value",
        "temporal_order_requirement": "longitudinal_followup",
        "time_fields": {"followup_time": "followup_years"},
        "sampling_design": {"strata": "stratum", "psu": "psu", "weight": "wt"},
        "alternative_explanations": ["Selection bias from differential exam participation"],
        "stop_conditions": ["Abandon if longitudinal follow-up duration is unavailable in frame"],
        "null_effect_plausible": False,
        "min_intersection_n": 100,
    }

    # Proposal B: look-alike question, cross-sectional design-aware estimand, expected near-zero difference -> MUST proceed!
    proposal_feasible_null = {
        "proposal_id": "nhanes-cross-sectional-null-plausible",
        "public_health_question": "What is the design-weighted cross-sectional prevalence difference of BMI>=30 between domain=1 and domain=0?",
        "target_population": "US civilian non-institutionalized population in NHANES 2015-2016 MEC frame",
        "estimand": "Survey-weighted cross-sectional prevalence contrast (descriptive, non-causal)",
        "exposure_field": "domain",
        "outcome_field": "value",
        "temporal_order_requirement": "cross_sectional_descriptive",
        "sampling_design": {"strata": "stratum", "psu": "psu", "weight": "wt"},
        "alternative_explanations": ["Healthy survivor selection among oldest age stratum"],
        "stop_conditions": ["Abandon if survey design columns or outcome measurements are absent"],
        "null_effect_plausible": True,
        "min_intersection_n": 100,
    }

    pa_path = tmp_path / "proposal_a.json"
    pb_path = tmp_path / "proposal_b.json"
    out_path = tmp_path / "pair_report.json"
    core.json_write(pa_path, proposal_unfeasible)
    core.json_write(pb_path, proposal_feasible_null)

    rc = feasibility.main([
        "pair",
        "--proposal-a", str(pa_path),
        "--proposal-b", str(pb_path),
        "--data", str(benchmark.DEV_DATA),
        "--dictionary", str(dict_path),
        "--out", str(out_path),
    ])
    assert rc == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["p_value_screened"] is False
    assert report["distinguished_feasibility"] is True
    assert report["decisions"]["nhanes-longitudinal-incident-obesity"] == "abandon"
    assert report["decisions"]["nhanes-cross-sectional-null-plausible"] == "proceed"

    res_a, res_b = report["pair"]
    assert any("missing_followup_time_column" in b for b in res_a["blockers"])
    assert res_b["null_effect_accepted"] is True
    assert res_b["sample_audit"]["n_intersection"] > 8000
    assert res_b["sampling_design_audit"]["strata_count"] == 15
    assert res_b["sampling_design_audit"]["lonely_psu_strata"] == []


def test_p_value_screening_rejected_and_narrow_supplement_decisions_work(tmp_path: Path) -> None:
    rows = []
    for i in range(80):
        rows.append({
            "id": i + 1,
            "exp_date": f"2023-01-{(i % 20) + 1:02d}",
            "out_date": f"2023-03-{(i % 20) + 1:02d}",
            "exposure": i % 2,
            "outcome": 1 if i % 4 == 0 else 0,
            "age": 65 + (i % 15),
        })
    csv_path = _write_csv(tmp_path / "cohort.csv", ["id", "exp_date", "out_date", "exposure", "outcome", "age"], rows)
    dict_path = tmp_path / "dict.json"
    core.json_write(dict_path, {"variables": {"exposure": "Drug A", "outcome": "Adverse event", "age": "Years"}})

    # 1. Explicit P-value screening attempt -> MUST abandon!
    p_hack = {
        "proposal_id": "p-hack-attempt",
        "public_health_question": "Keep only exposures with p < 0.05",
        "target_population": "Adults >=65",
        "estimand": "Risk difference",
        "exposure_field": "exposure",
        "outcome_field": "outcome",
        "temporal_order_requirement": "exposure_before_outcome",
        "time_fields": {"exposure_time": "exp_date", "outcome_time": "out_date"},
        "alternative_explanations": ["Confounding by indication"],
        "stop_conditions": ["Abandon if temporal sequence missing"],
        "use_p_value_screen": True,
        "min_intersection_n": 50,
    }
    res_hack = feasibility.check_topic_feasibility(p_hack, csv_path, dictionary_path=dict_path)
    assert res_hack["decision"] == "abandon"
    assert "p_value_screening_forbidden" in res_hack["blockers"]

    # 2. Missing optional covariate + borderline N -> MUST narrow!
    p_narrow = {
        "proposal_id": "narrow-missing-cov",
        "public_health_question": "Does Drug A precede adverse event?",
        "target_population": "Adults >=65",
        "estimand": "Adjusted risk difference",
        "exposure_field": "exposure",
        "outcome_field": "outcome",
        "covariate_fields": ["age", "egfr_baseline"],  # egfr_baseline absent
        "temporal_order_requirement": "exposure_before_outcome",
        "time_fields": {"exposure_time": "exp_date", "outcome_time": "out_date"},
        "alternative_explanations": ["Renal confounding"],
        "stop_conditions": ["Narrow if renal biomarker missing"],
        "min_intersection_n": 100,  # 80 >= 50 but < 100
    }
    res_narrow = feasibility.check_topic_feasibility(p_narrow, csv_path, dictionary_path=dict_path)
    assert res_narrow["decision"] == "narrow"
    assert any("missing_covariate_columns" in r for r in res_narrow["narrow_reasons"])

    # 3. Missing dictionary documentation / stop conditions -> supplement_evidence!
    p_supp = {
        "proposal_id": "supplement-doc",
        "public_health_question": "Does Drug A precede adverse event?",
        "target_population": "Adults >=65",
        "estimand": "Risk difference",
        "exposure_field": "exposure",
        "outcome_field": "outcome",
        "covariate_fields": ["age"],
        "temporal_order_requirement": "exposure_before_outcome",
        "time_fields": {"exposure_time": "exp_date", "outcome_time": "out_date"},
        "alternative_explanations": [],  # missing!
        "stop_conditions": [],           # missing!
        "min_intersection_n": 50,
    }
    res_supp = feasibility.check_topic_feasibility(p_supp, csv_path, dictionary_path=dict_path)
    assert res_supp["decision"] == "supplement_evidence"
    assert any("incomplete_protocol_fields" in r for r in res_supp["supplement_reasons"])
