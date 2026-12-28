"""Replay the public controls. No agent, network, study writes, or scientific signoff."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree

from epistat import benchmark, core

LAB = benchmark.DEV_LAB
RECORDS = core.ROOT / "workflow/tasks/research-monitor/monthly"
DESIGN_SHA = "5d6f74aff169c58590e734d58f92a0fa77311f1723e0fc290752c2e76814b1a0"
TASKS = {"development": "A.json", "transfer": "B.json"}
WRITING_TESTS = (
    "tests/test_benchmark_stage1.py::test_required_figures_are_whole_numeric_values",
    "tests/test_benchmark_stage1.py::test_writing_distinguishes_ranges_and_conflicting_denominators",
    "tests/test_benchmark_stage1.py::test_group_separator_and_percent_spacing",
    "tests/test_stage4_cross_deliverable_binding.py::test_failed_claim_audit_reports_evidence_before_publishing",
    "tests/test_estimand_audit.py::test_identical_numbers_different_context",
    "tests/test_estimand_audit.py::test_compact_han_contrast_direction",
    "tests/test_estimand_audit.py::test_compact_contrast_metadata_and_word_boundaries",
    "tests/test_estimand_audit.py::test_free_prose_is_never_automatically_verified",
    "tests/test_estimand_audit.py::test_named_risk_comparison",
    "tests/test_estimand_audit.py::test_named_risk_screen_scope",
    "tests/test_estimand_audit.py::test_named_risk_sentence_boundaries",
    "tests/test_estimand_audit.py::test_named_risk_subject_and_soft_wrapping",
    "tests/test_estimand_audit.py::test_check_exact_artifacts_before_closing",
    "tests/test_estimand_audit.py::test_report_both_populations_but_check_the_final_one",
    "tests/test_estimand_audit.py::test_projection_and_round_isolation",
    "tests/test_estimand_audit.py::test_sensitivity_name_cannot_replace_review_evidence",
)


def inputs():
    design = LAB / "design.json"
    if core.digest(design) != DESIGN_SHA:
        raise ValueError("Public replay design changed")
    sources = {row["path"]: row["sha256"] for row in core.json_read(design)["sources"]}
    sealed = core.json_read(LAB / "current.json")["reference"]["sealed_sha256"]
    for name in ("reference.R", *TASKS.values()):
        sources["reference/outputs/" + name] = sealed[name]
    paths = [LAB / "replay.py", design, Path(__file__).resolve(), benchmark.CANDIDATE_DOMAIN_R,
             Path(benchmark.__file__).resolve(), core.ROOT / ".agents/skills/epistat-research/SKILL.md",
             core.ROOT / "src/epistat/writing_render.py", core.ROOT / "src/epistat/core.py",
             core.ROOT / "src/epistat/runtime.py", LAB / "current.json"]
    paths.extend(core.ROOT / "src/epistat" / name for name in
                 ("autopilot.py", "estimand_audit.py", "writing_audit.py", "convergence.py", "branch_explorer.py",
                  "environments.py"))
    paths.extend(core.ROOT / node.split("::")[0] for node in WRITING_TESTS)
    for name, expected in sources.items():
        path = LAB / name
        if core.digest(path) != expected:
            raise ValueError(f"Drift in frozen input {name}")
        paths.append(path)
    return {p.relative_to(core.ROOT).as_posix(): core.digest(p) for p in paths}


def matches(check, target, count):
    actual = check.get("actual")
    reference = check.get("reference")
    if not all(type(v) in (float, int) and -sys.float_info.max <= v <= sys.float_info.max
               for v in (actual, reference, target)):
        return False
    limit = 0 if count else 1e-10 + 1e-9 * abs(target)
    return (check.get("pass") is True and abs(reference - target) <= limit
            and abs(actual - target) <= limit and abs(actual - reference) <= limit)


def replay(task):
    process = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(LAB / "replay.py"), task],
        cwd=core.ROOT, capture_output=True, encoding="utf-8", errors="replace", timeout=150,
    )
    if process.returncode not in (0, 1) or not process.stdout.strip():
        raise RuntimeError(f"Replay failed (exit {process.returncode})")
    result = json.loads(process.stdout)
    json.dumps(result, allow_nan=False)  # A bad replay must not prevent recording the remaining tasks.
    metrics = core.json_read(LAB / "design.json")["metrics"]
    fields = set(metrics["counts"] + metrics["continuous"])
    frozen = core.json_read(LAB / "reference/outputs" / TASKS[task])
    checks = result["checks"]
    discrepancies = sorted(field for field in fields if field not in checks or not matches(
        checks[field], frozen[field], field in metrics["counts"]))
    ok = (process.returncode == 0 and set(checks) == fields and result["total"] == result["passed"] == 14
          and not discrepancies)
    return {"ok": ok, "exit": process.returncode, "comparison": result, "discrepancies": discrepancies}


def controls():
    with tempfile.TemporaryDirectory() as tmp:
        outcome = benchmark.run_nhanes_subpop_benchmark(Path(tmp))
    summary = outcome["summary"]
    ok = (summary["all_assertions_passed"] is True and summary["execution_failures"] == 0
          and summary["normal_controls_passed"] == summary["normal_controls_total"] == 1
          and summary["injected_errors_localized_correctly"] == summary["injected_errors_total"] == 7
          and summary["severe_error_leaks"] == 0)
    return {"ok": ok, "summary": summary, "verdict_sha256": outcome["deterministic_verdict_sha256"],
            "cases": {c["case_id"]: c["localization_correct"] for c in outcome["cases"]}}


def writing():
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "tests.xml"
        process = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--junitxml", str(report), *WRITING_TESTS], cwd=core.ROOT, capture_output=True, timeout=90,
        )
        cases = ElementTree.parse(report).findall(".//testcase")
    passed = sum(all(c.find(tag) is None for tag in ("failure", "error", "skipped")) for c in cases)
    return {"ok": process.returncode == 0 and len(cases) == passed and passed >= 45,
            "exit": process.returncode, "passed": passed, "total": len(cases)}


def run():
    start = time.monotonic()
    result = {"started": core.now(), "scope": "known development and transfer cases only",
              "superiority_claimed": False, "expected_checks": [*TASKS, "controls", "writing"],
              "checks": {}, "status": "failed"}
    try:
        result["inputs"] = inputs()
        for task in result["expected_checks"]:
            try:
                part = replay(task) if task in TASKS else {"controls": controls, "writing": writing}[task]()
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError,
                    subprocess.SubprocessError, ElementTree.ParseError) as exc:
                part = {"ok": False, "error": type(exc).__name__}
            result["checks"][task] = part
        if inputs() != result["inputs"]:
            raise ValueError("Inputs changed during replay")
        if all(c["ok"] for c in result["checks"].values()):
            result["status"] = "passed"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["error"] = str(exc)[:240]
    result["elapsed_seconds"] = round(time.monotonic() - start, 2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="Retain this measurement in the monthly evidence file")
    args = parser.parse_args(argv)
    result = run()
    if args.record:
        target = RECORDS / (result["started"][:7] + ".json")
        attempts = core.json_read(target) if target.exists() else []
        attempts.append(result)
        core.json_write(target, attempts)
        print(f"{target}  measurement {len(attempts)}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
