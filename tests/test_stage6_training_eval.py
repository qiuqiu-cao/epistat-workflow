"""Section 6 regression tests: family-disjoint training pool, readiness check, and A/B/C accounting."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from epistat import core, training_eval


def test_training_readiness_and_bogus_condition_c_rejection(tmp_path: Path) -> None:
    rd = training_eval.inspect_training_readiness()
    assert rd["external_paid_api_called"] is False
    assert rd["accounting"]["optimizer_steps"] == 0
    assert rd["accounting"]["trainable_weights_updated"] is False

    # Missing receipt -> honestly pending
    c_none = training_eval.validate_condition_c_receipt(None)
    assert c_none["status"] == "pending_trainable_base_and_optimizer_run"
    assert c_none["eligible_as_model_training"] is False

    # Fake prompt-only receipt claiming model training with 0 optimizer steps -> MUST raise!
    fake_rec = tmp_path / "fake_training_receipt.json"
    core.json_write(fake_rec, {"optimizer_steps": 0, "trainable_weights_updated": False, "prompt_tweaks": 3})
    with pytest.raises(ValueError, match="optimizer_steps > 0"):
        training_eval.validate_condition_c_receipt(fake_rec)


def test_family_disjoint_survey_training_pool_and_abc_comparator(tmp_path: Path) -> None:
    pool_dir = tmp_path / "train_pool"
    summary = training_eval.build_survey_training_pool(pool_dir, n_frames=4)
    assert summary["samples_count"] == 4
    assert summary["family_id"] == training_eval.TRAIN_FAMILY_ID
    assert summary["split_disjointness"]["strictly_disjoint"] is True
    assert summary["accounting"]["model_training"] is False
    assert summary["accounting"]["optimizer_steps"] == 0

    lines = Path(summary["jsonl_path"]).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 4
    records = [json.loads(line) for line in lines]
    assert {r["failed_action"]["defect_layer"] for r in records} == {
        "survey_design",
        "point_estimate",
        "interval",
        "writing",
    }
    assert all(r["independent_r_verification"]["verified"] is True for r in records)

    # Run full A vs B vs C(pending) comparison via official CLI entry
    abc_dir = tmp_path / "abc_eval"
    assert training_eval.main(["compare-abc", "--out-dir", str(abc_dir)]) == 0
    comp = json.loads((abc_dir / "abc_comparison_report.json").read_text(encoding="utf-8"))
    assert comp["condition_A_old_workflow_plus_base"]["dev_nhanes_injected_fault_leaks"] == "7/7"
    assert comp["condition_A_old_workflow_plus_base"]["unseen_3family_severe_error_leaks"] == "9/9"
    assert comp["condition_B_new_workflow_plus_same_base"]["dev_nhanes_exact_localization"] == "7/7"
    assert comp["condition_B_new_workflow_plus_same_base"]["unseen_3family_severe_error_leaks"] == "0/9"
    assert comp["condition_B_new_workflow_plus_same_base"]["unseen_3family_valid_false_rejects"] == "0/3"
    assert comp["condition_B_new_workflow_plus_same_base"]["model_training"] is False
    assert comp["condition_B_new_workflow_plus_same_base"]["gain_attribution"] == "not_measured"
    assert comp["model_calls"] == 0
    assert comp["three_way_accounting"]["capability_evaluation_A_vs_B"] == "not_measured_rule_regression_only"
    assert comp["condition_C_new_workflow_plus_trained_adapter"]["status"] == "pending_trainable_base_and_optimizer_run"
