"""End-to-end tests for Bare Single-Shot vs 7-Stage Autopilot (+ Warm-Memory) across 4 families."""
from __future__ import annotations

import json
from pathlib import Path

from epistat import live_benchmark


def test_bare_vs_autopilot_four_families_and_warm_memory_evolution(tmp_path: Path) -> None:
    out_dir = tmp_path / "lb_run"
    rc = live_benchmark.main(["--out-dir", str(out_dir), "--mode", "offline-sim"])
    assert rc == 0

    rep = json.loads((out_dir / "live_benchmark_report.json").read_text(encoding="utf-8"))
    s = rep["summary"]
    assert rep["tasks_total"] == 4
    # Bare single-shot passes 0/4 against independent R references
    assert s["bare_single_shot_r_verified"] == "0/4"
    # Full 7-stage autopilot heals and passes 4/4 against independent R references + bound pub + visual QA!
    assert s["autopilot_r_verified"] == "4/4"
    assert s["autopilot_full_bound_pub_and_visual_qa"] == "4/4"
    # Cold start needed self-healing (0/4 first-round), whereas Warm Memory passed 4/4 on Round 1!
    assert s["cold_start_first_round_pass"] == "0/4"
    assert s["warm_memory_first_round_pass"] == "4/4"
    assert s["cross_run_memory_metrics"]["prevented_recurrences"] == 0
    assert s["cross_run_memory_metrics"]["retrieved_before_first_pass"] >= 4
    assert s["paired_first_pass_delta"] == 1
    assert rep["accounting"]["model_training"] is False
    assert rep["accounting"]["optimizer_steps"] == 0
    assert rep["accounting"]["live_external_llm_called"] is False
