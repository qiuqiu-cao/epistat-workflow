"""Exercise the phase-two CLI with a real smoke run and preserved audit evidence."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys

from epistat.core import ROOT, code_fingerprint, digest, json_read, json_write, now, study_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", default="survey_missingness", nargs="?")
    args = parser.parse_args()
    study = study_path(args.study)
    label = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S%f")
    folder = study / "reports/workflow_validation" / label
    folder.mkdir(parents=True, exist_ok=False)
    evidence = {"created_at": now(), "study_id": args.study, "code_sha256": code_fingerprint(),
                "evidence_class": "IMPLEMENTATION_VALIDATION / smoke demonstration", "commands": [], "status": "running"}
    log = folder / "validation.json"

    def run_cli(*arguments, expected=0):
        command = [sys.executable, "-m", "epistat", *arguments]
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        process = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                                 text=True, encoding="utf-8", timeout=180)
        record = {"command": command, "return_code": process.returncode,
                  "stdout": process.stdout, "stderr": process.stderr, "expected_return_code": expected}
        evidence["commands"].append(record)
        json_write(log, evidence)
        print(f"{arguments[0]}: return_code={process.returncode}", flush=True)
        if process.returncode != expected:
            raise AssertionError(f"Unexpected CLI result: {arguments}: {process.stderr}")
        return process.stdout

    def value(output, key):
        return next(line[len(key) + 1:] for line in output.splitlines() if line.startswith(key + "="))

    try:
        review_states = {str(p.relative_to(study)): digest(p) for p in
                         [study / "literature/review_matrix.csv", study / "literature/claim_support.csv"] if p.exists()}
        existing_runs = set((study / "runs").iterdir())
        review_file = Path(value(run_cli("plan-review", args.study), "REVIEW"))
        review_id = review_file.parent.name
        assert json_read(review_file)["decision"] == "pending"
        run_cli("simulate", args.study, "--profile", "formal", expected=1)
        run_cli("simulate", args.study, "--profile", "formal", "--review", review_id, expected=1)
        assert set((study / "runs").iterdir()) == existing_runs
        evidence["formal_preflight"] = {"review_id": review_id, "decision": "pending",
                                        "missing_and_pending_refused": True, "no_formal_run_created": True}

        output = run_cli("simulate", args.study, "--profile", "smoke")
        run_id = value(output, "RUN_ID")
        smoke = study / "runs" / run_id
        before = {p.name: digest(p) for p in (smoke / "checkpoints").glob("*.json")}
        run_cli("simulate", args.study, "--profile", "smoke", "--resume", run_id)
        after = {p.name: digest(p) for p in (smoke / "checkpoints").glob("*.json")}
        assert before and before == after
        with (smoke / "report/replicate_results.csv").open(encoding="utf-8", newline="") as stream:
            attempts = list(csv.DictReader(stream))
        evidence["smoke"] = {"run_id": run_id, "checkpoint_count": len(before), "method_attempts": len(attempts),
                             "method_failures": sum(r["status"] != "ok" for r in attempts),
                             "resume_checkpoint_hashes_unchanged": True, "checkpoint_sha256": before}
        index = __import__("json").loads(run_cli("index", args.study))
        assert index["status"] == "ready" and index["error_count"] == 0
        evidence["index"] = index
        queries = [("Monte Carlo", None), ("缺失", None), ("imputation", "PMID30652356")]
        evidence["searches"] = []
        for query, source in queries:
            arguments = ["search", args.study, query, "--limit", "3"]
            if source:
                arguments += ["--source", source]
            result = __import__("json").loads(run_cli(*arguments))
            assert result["hit_count"] > 0 and result["retrieval_is_not_verification"] is True
            for hit in result["hits"]:
                assert digest(study / hit["path"]) == hit["source_sha256"]
                assert hit["location"]
                if source:
                    assert hit["source_id"] == source
            evidence["searches"].append(result)
        unchanged = all(digest(study / path) == expected for path, expected in review_states.items())
        assert unchanged
        evidence["manual_read_and_claim_states_unchanged"] = unchanged
        run_cli("workflow", args.study)
        audited = run_cli("audit", args.study)
        state_path = Path(value(audited, "WORKFLOW"))
        state = json_read(state_path)
        assert state["machine_audit"] == "pass" and state["knowledge"]["status"] == "ready"
        run_state = next(r for r in state["runs"] if r["run_id"] == run_id)
        assert run_state["source_freshness"] == "pass" and run_state["report_integrity"] == "pass"
        evidence["workflow"] = {"status_file": str(state_path), "dashboard": value(audited, "REPORT"),
            "handoff": value(audited, "HANDOFF"), "machine_audit": state["machine_audit"],
            "scientific_approval": state["scientific_approval"], "new_report_source_freshness": run_state["source_freshness"],
            "historical_reports_freshness_unrecorded": [r["run_id"] for r in state["runs"] if r["source_freshness"] == "not_recorded"]}
        assert evidence["code_sha256"] == code_fingerprint()
        evidence.update(status="passed", finished_at=now())
    except BaseException as exc:
        evidence.update(status="failed", finished_at=now(), error=str(exc))
        json_write(log, evidence)
        raise
    json_write(log, evidence)
    print(f"VALIDATION={log}")
    print(f"REPORT={evidence['workflow']['dashboard']}")


if __name__ == "__main__":
    main()
