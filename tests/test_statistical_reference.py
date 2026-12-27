import json
from pathlib import Path
import subprocess

import pytest

from epistat.core import ROOT, r_environment, rscript_path


@pytest.fixture(scope="module")
def reference_evidence(tmp_path_factory):
    work = tmp_path_factory.mktemp("独立统计核对")
    evidence = work / "reference_evidence.json"
    script = Path(__file__).parent / "reference_statistics.R"
    engine = ROOT / "src/epistat/r/engine.R"
    proc = subprocess.run([rscript_path(), "--vanilla", str(script), str(engine), str(evidence), str(work)],
                          cwd=ROOT, env=r_environment(), capture_output=True, timeout=120)
    assert proc.returncode == 0, proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
    assert "ALL_INDEPENDENT_REFERENCES_PASSED" in proc.stdout.decode("utf-8", errors="replace")
    return json.loads(evidence.read_text(encoding="utf-8"))


@pytest.mark.integration
@pytest.mark.parametrize("reference", ["weights", "finite_truth", "design_variance", "domain", "mi", "interval", "reproducibility", "checkpoint_resume"])
def test_independent_r_references(reference_evidence, reference):
    assert reference in reference_evidence
