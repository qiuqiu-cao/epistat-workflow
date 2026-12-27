"""Replay offline positive/negative checks on real recorded demo metadata.

This validates tool behavior and internal consistency, not scientific claims.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
from pathlib import Path
import subprocess
import sys

from epistat import core
from epistat.github_tools import fresh_output, pinned_script


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study")
    parser.add_argument("--run", required=True)
    parser.add_argument("--references", required=True, help="Study-relative CSL JSON from reviewed bibliography pilot")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    study = core.study_path(args.study)
    from epistat.github_tools import local_input
    source = local_input(study, f"runs/{args.run}/report/replicate_results.csv")
    reference_source = local_input(study, args.references)
    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    references = core.json_read(reference_source)
    output = fresh_output(study, args.output)
    success_count = sum(r["status"] == "ok" for r in rows)
    fact = {"fact_id": "N001", "concept": "recorded_method_success", "section": "Results",
            "value": 100 * success_count / len(rows), "unit": "percent", "numerator": success_count,
            "denominator": len(rows), "sample_size": len(rows), "analysis_set": "recorded_method_records",
            "evidence_ids": ["E001"]}
    repeat = {**fact, "fact_id": "N002", "section": "Diagnostic summary"}
    registry = {"schema_version": "1.0", "numeric_facts": [fact, repeat],
                "methods": [{"method_id": "M001", "name": "Recorded-result descriptive diagnostic",
                             "analysis_intent": "descriptive", "protocol_status": "not_applicable", "outcome_ids": ["O001"]}],
                "results": [{"result_id": "R001", "method_id": "M001", "outcome_id": "O001",
                             "analysis_intent": "descriptive", "sample_size": len(rows),
                             "evidence_ids": ["E001"], "reported_sections": ["Results", "Diagnostic summary"]}]}
    core.json_write(output / "consistency_valid.json", registry)
    corrupt = copy.deepcopy(registry)
    corrupt["numeric_facts"][1]["denominator"] = len(rows) * 10
    core.json_write(output / "consistency_bad_denominator.json", corrupt)
    def bib(record, key=None):
        fields = {"author": " and ".join(a.get("literal", ", ".join([a.get("family", ""), a.get("given", "")])) for a in record["author"]),
                  "title": record["title"], "journal": record["container-title"],
                  "year": record["issued"]["date-parts"][0][0]}
        for field, bib_field in [("DOI", "doi"), ("volume", "volume"), ("issue", "number"), ("page", "pages"), ("URL", "url")]:
            if record.get(field): fields[bib_field] = record[field]
        return "@article{" + (key or record["id"]) + ",\n" + ",\n".join("  " + k + " = {" + str(v) + "}" for k, v in fields.items()) + "\n}\n"
    (output / "references_valid.bib").write_text("\n".join(bib(r) for r in references), encoding="utf-8")
    (output / "references_duplicate.bib").write_text((output / "references_valid.bib").read_text(encoding="utf-8") + bib(references[0], "duplicate_first"), encoding="utf-8")
    (output / "references_invalid.bib").write_text("@article{bad, author={Known author}, journal={Known journal}, year={year_unknown}}\n", encoding="utf-8")
    consistency = pinned_script("scientific-agent", "skills/scientific-writing/scripts/check_consistency.py")
    validation = pinned_script("scientific-agent", "skills/citation-management/scripts/validate_citations.py")
    formatting = pinned_script("scientific-agent", "skills/citation-management/scripts/format_bibtex.py")
    operations = [
        ("consistency_valid", consistency, [output / "consistency_valid.json"], 0),
        ("consistency_bad_denominator", consistency, [output / "consistency_bad_denominator.json"], 1),
        ("references_valid", validation, [output / "references_valid.bib", "--report", output / "references_valid_report.json"], 0),
        ("references_invalid", validation, [output / "references_invalid.bib", "--report", output / "references_invalid_report.json"], 1),
        ("references_deduplicate", formatting, [output / "references_duplicate.bib", "--deduplicate", "-o", output / "references_deduplicated.bib"], 0)]
    checks = []
    for name, script, arguments, expected in operations:
        command = [sys.executable, "-B", str(script), *map(str, arguments)]
        result = subprocess.run(command, cwd=core.ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        (output / (name + "_stdout.txt")).write_text(result.stdout, encoding="utf-8")
        (output / (name + "_stderr.txt")).write_text(result.stderr, encoding="utf-8")
        checks.append({"name": name, "command": command, "script_sha256": core.digest(script),
                       "returncode": result.returncode, "expected_returncode": expected, "passed": result.returncode == expected})
    bad_report = json.loads((output / "consistency_bad_denominator_stdout.txt").read_text(encoding="utf-8"))
    codes = {i["code"] for i in bad_report["issues"]}
    checks.append({"name": "deliberate_denominator_error_identified", "passed": "PERCENT_DENOMINATOR_MISMATCH" in codes, "codes": sorted(codes)})
    invalid = core.json_read(output / "references_invalid_report.json")
    checks.append({"name": "deliberate_missing_title_and_year_errors_identified",
                   "passed": {e["type"] for e in invalid["errors"]} >= {"missing_required_field", "invalid_year"}})
    # Count actual parsed records through the upstream parser; braces inside titles do not distort the check.
    sys.path.insert(0, str(formatting.parent))
    from _common import parse_bibtex_file
    actual = len(parse_bibtex_file(str(output / "references_deduplicated.bib")))
    checks.append({"name": "duplicate_removed", "input_records": len(references) + 1,
                   "output_records": actual, "passed": actual == len(references)})
    provenance = {"schema_version": 1, "recorded_at": core.now(), "status": "passed" if all(c["passed"] for c in checks) else "failed",
                  "inputs": {str(source): core.digest(source), str(reference_source): core.digest(reference_source)},
                  "evidence_locations": {"E001": {"path": str(source), "sha256": core.digest(source), "field": "status, all method records"}},
                  "scope": "Real recorded demo counts and reviewed metadata; offline format and consistency checks plus intentional errors, no new scientific inference",
                  "checks": checks}
    provenance["outputs_sha256"] = {p.name: core.digest(p) for p in output.iterdir() if p.is_file()}
    core.json_write(output / "validation.json", provenance)
    print(json.dumps({"status": provenance["status"], "checks": len(checks), "output": str(output)}, ensure_ascii=True))
    return 0 if provenance["status"] == "passed" else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
