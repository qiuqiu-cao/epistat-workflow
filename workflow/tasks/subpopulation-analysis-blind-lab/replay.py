"""Re-run a candidate and the independent R estimator on a development or transfer task."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile
from epistat.core import ROOT, rscript_path, r_environment

BASE = Path(__file__).resolve().parent

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def compare(candidate, reference, design):
    checks = {}
    for field in design["metrics"]["counts"] + design["metrics"]["continuous"]:
        actual, target = candidate.get(field), reference[field]
        valid = type(actual) in (int, float) and math.isfinite(actual)
        if type(target) not in (int, float) or not math.isfinite(target):
            raise ValueError(f"Invalid independent reference for {field}")
        delta = abs(actual-target) if valid else None
        limit = 0 if field in design["metrics"]["counts"] else 1e-10 + 1e-9 * abs(target)
        checks[field] = {"actual": actual, "reference": target, "absolute_error": delta, "pass": valid and delta <= limit}
    return {"passed": sum(c["pass"] for c in checks.values()), "total": len(checks), "checks": checks}

def execute(script, folder, output):
    subprocess.run([rscript_path(), "--vanilla", str(script), str(folder / "data.csv"),
                    str(folder / "spec.json"), str(output)], env=r_environment(), check=True)
    return read(output)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("development","transfer"))
    p.add_argument("--candidate", type=Path, default=ROOT / "src/epistat/r/domain_estimate.R")
    a = p.parse_args()
    folder = BASE / "materials" / a.task
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ref = execute(BASE / "reference/outputs/reference.R", folder, tmp / "ref.json")
        candidate = execute(a.candidate, folder, tmp / "candidate.json")
        verdict = compare(candidate, ref, read(BASE / "design.json"))
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    return 0 if verdict["passed"] == verdict["total"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
