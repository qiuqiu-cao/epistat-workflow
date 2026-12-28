"""Unified verification entrypoint: repo_guard + ruff + mypy + pytest + health_current.

Defaults to isolated project tools (`.venv-dev` and `.venv`), never silently
passing when optional dev tools (`ruff`/`mypy`) are unavailable unless
`--allow-degraded` is explicitly requested.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[1]


def _find_tool(name: str, *, root: Path = ROOT, allow_system: bool = False) -> str | None:
    exe = f"{name}.exe" if sys.platform == "win32" else name
    for candidate in (
        root / ".venv-dev" / "Scripts" / exe,
        root / ".venv-dev" / "bin" / name,
        root / ".venv" / "Scripts" / exe,
        root / ".venv" / "bin" / name,
    ):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name) if allow_system else None


def _run(label: str, cmd: list[str], *, cwd: Path = ROOT) -> dict[str, Any]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-12:])
    return {
        "check": label,
        "cmd": cmd,
        "returncode": proc.returncode,
        "status": "pass" if proc.returncode == 0 else "fail",
        "output_tail": tail,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run governance, lint, type, test, and health checks.")
    parser.add_argument(
        "--mode",
        choices=["governance", "full"],
        default="governance",
        help="governance (default): guards + lint + mypy + contract/guard/statistical-ref/isolation tests + health; full: full pytest suite",
    )
    parser.add_argument("--allow-degraded", action="store_true", help="Exit 0 even if optional ruff/mypy are unavailable")
    parser.add_argument("--allow-system-tools", action="store_true", help="Fallback to system PATH if .venv-dev lacks ruff/mypy")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args(argv)

    py_venv = ROOT / (".venv/Scripts/python.exe" if sys.platform == "win32" else ".venv/bin/python")
    py = str(py_venv) if py_venv.is_file() else sys.executable

    results: list[dict[str, Any]] = []
    results.append(_run("repo_guard", [py, str(ROOT / "scripts" / "repo_guard.py")]))

    ruff = _find_tool("ruff", allow_system=args.allow_system_tools)
    if ruff:
        results.append(_run("ruff", [ruff, "check", "src", "scripts", "tests"]))
    else:
        results.append({
            "check": "ruff",
            "status": "degraded",
            "returncode": 127,
            "output_tail": "ruff not installed in .venv-dev/.venv (pass --allow-degraded to tolerate offline fallback)",
        })

    mypy = _find_tool("mypy", allow_system=args.allow_system_tools)
    if mypy:
        mypy_targets = [
            "src/epistat/contracts.py",
            "src/epistat/core.py",
            "src/epistat/data.py",
            "src/epistat/review.py",
            "src/epistat/workflow.py",
            "src/epistat/exports.py",
            "src/epistat/cli.py",
            "scripts/repo_guard.py",
            "scripts/check_all.py",
        ]
        results.append(_run("mypy", [mypy, "--python-executable", py, *mypy_targets]))
    else:
        results.append({
            "check": "mypy",
            "status": "degraded",
            "returncode": 127,
            "output_tail": "mypy not installed in .venv-dev/.venv (pass --allow-degraded to tolerate offline fallback)",
        })

    if args.mode == "governance":
        pytest_cmd = [
            py, "-m", "pytest", "-q",
            "tests/test_contracts.py",
            "tests/test_competition.py",
            "tests/test_selection_decisions.py",
            "tests/test_empirical_path.py",
            "tests/test_paper_workshop.py",
            "tests/test_paper_review.py",
            "tests/test_research_assurance.py",
            "tests/test_source_refresh.py",
            "tests/test_decision_intervals.py",
            "tests/test_architecture_guards.py",
            "tests/test_statistical_reference.py",
            "tests/test_isolation.py",
            "tests/test_command_boundaries.py",
            "tests/test_script_boundaries.py",
            "tests/test_delivery_boundaries.py",
            "tests/test_research_ideas.py::test_search_after_cutoff_keeps_real_date_and_validates_bound_coverage",
            "tests/test_research_ideas.py::test_scan_binding_rejects_misassigned_sources",
            "tests/test_research_ideas.py::test_scan_distinct_evidence_id_and_supplementary_gaps",
            "tests/test_research_ideas.py::test_scan_rechecks_each_source_and_result_without_losing_deduplication",
            "tests/test_research_ideas.py::test_scan_validation_does_not_accept_relabelled_manual_evidence",
            "tests/test_research_ideas.py::test_scan_internal_link_needs_exact_named_scope",
            "tests/test_research_ideas.py::test_external_hit_cannot_point_to_an_unrelated_snapshot",
            "tests/test_research_ideas.py::test_registered_reading_is_separate_from_the_imported_result",
            "tests/test_research_ideas.py::test_reading_is_verified_against_observations_not_edited_draft",
            "tests/test_research_ideas.py::test_reading_uses_all_original_hits_in_either_order",
            "tests/test_research_ideas.py::test_reading_cannot_discard_a_conflict_even_when_another_key_matches",
            "tests/test_research_ideas.py::test_earlier_idea_schema_requires_the_original_external_source",
            "tests/test_research_ideas.py::test_unobserved_publication_number_cannot_be_added_to_a_real_link",
            "tests/test_research_ideas.py::test_a_claimed_link_cannot_join_two_disconnected_identifiers",
            "tests/test_idea_radar.py::test_scans_preserve_source_identity_and_dates",
            "tests/test_idea_radar.py::test_missing_id_cannot_bridge_distinct_dois",
            "tests/test_idea_radar.py::test_ambiguous_merged_legacy_records_do_not_prove_dates",
            "tests/test_idea_radar.py::test_deduplicated_identifier_chain_keeps_a_real_link_for_each_source",
            "tests/test_idea_radar.py::test_conflicting_registration_ids_do_not_match_by_title_or_link",
            "tests/test_continuity.py::test_manual_envelope_without_usable_data_is_repair",
            "tests/test_continuity.py::test_valid_zero_and_mixed_method_results_still_require_review",
            "tests/test_idea_radar.py::test_local_comparison_is_named_current_and_never_implicit",
            "tests/test_research_skills.py::test_drafts_are_not_inputs_to_planning_or_experiment",
            "tests/test_research_skills.py::test_even_hashed_study_text_is_not_a_method_or_registry",
        ]
    else:
        pytest_cmd = [py, "-m", "pytest", "-q"]
    results.append(_run("pytest", pytest_cmd))
    results.append(_run("health_current", [py, "-X", "utf8", str(ROOT / "scripts" / "health_current.py")]))

    hard_failed = [r for r in results if r["status"] == "fail"]
    degraded = [r for r in results if r["status"] == "degraded"]
    overall_ok = (not hard_failed) and (not degraded or args.allow_degraded)
    overall_status = "pass" if not hard_failed and not degraded else ("degraded" if overall_ok else "fail")
    summary = {"status": overall_status, "mode": args.mode, "checks": results}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"[{r['status'].upper():11s}] {r['check']} (exit={r['returncode']})")
            if r["status"] != "pass" and r["output_tail"]:
                for line in r["output_tail"].splitlines():
                    print(f"    {line}")
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
