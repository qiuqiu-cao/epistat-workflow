"""Stage 5 regression tests: unseen 3-family sealed benchmark, independent R references, and seal lock."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from epistat import unseen_eval


def test_split_disjointness_enforced() -> None:
    manifest = unseen_eval.verify_split_disjointness()
    assert manifest["strictly_disjoint"] is True
    assert manifest["overlaps"] == {"train_dev": [], "train_sealed": [], "dev_sealed": []}
    with pytest.raises(ValueError, match="Split contamination"):
        unseen_eval.verify_split_disjointness(
            train_families=("survival_cohort",),
            dev_families=("survey_subpopulation",),
            sealed_families=("survival_cohort", "matched_case_control", "interrupted_time_series"),
        )


def test_unseen_three_family_sealed_suite_runs_independent_r_and_enforces_single_use_seal(tmp_path: Path) -> None:
    lock_path = tmp_path / "freeze_lock.json"
    out_dir = tmp_path / "sealed_run"

    assert unseen_eval.main(["freeze", "--out", str(lock_path), "--model", "frozen-base-v1"]) == 0
    assert unseen_eval.main(["run-sealed", "--out-dir", str(out_dir), "--freeze-lock", str(lock_path)]) == 0

    report = json.loads((out_dir / "unseen_eval_report.json").read_text(encoding="utf-8"))
    overall = report["overall"]
    assert overall["families_evaluated"] == 3
    assert overall["tasks_total"] == 12
    assert overall["old_baseline_severe_error_leaks"] == "9/9"
    assert overall["new_workflow_severe_error_leaks"] == "0/9"
    assert overall["new_workflow_valid_false_rejects"] == "0/3"
    assert overall["new_workflow_reference_replay_pass_rate"] == 1.0
    assert report["accounting"]["blind_repair_measured"] is False
    assert report["accounting"]["model_calls"] == 0
    assert overall["pairwise_new_vs_old"] == {"win": 9, "tie": 3, "loss": 0}
    assert report["baselines_status"]["native_aris"]["superiority_claimed"] is False
    assert report["baselines_status"]["human_peer_review"]["status"] == "pending"
    assert report["accounting"]["model_training"] is False
    assert report["accounting"]["optimizer_steps"] == 0

    # Verify all 3 unseen families executed real R references
    for fam in unseen_eval.SEALED_FAMILIES:
        fam_rep = report["by_family"][fam]
        assert fam_rep["tasks_total"] == 4
        assert fam_rep["new_workflow"]["severe_error_leaks"] == "0/3"
        assert fam_rep["new_workflow"]["valid_false_rejects"] == "0/1"

    # Single-use seal enforcement: second blind evaluation on the same consumed directory MUST fail!
    with pytest.raises(ValueError, match="already consumed"):
        unseen_eval.run_sealed_unseen_evaluation(out_dir, freeze_lock_path=lock_path)
