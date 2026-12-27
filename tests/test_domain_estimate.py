import csv
import json
import math
import subprocess
import sys

import pytest
from scipy.stats import t

from epistat.core import ROOT


def invoke(data, spec):
    return subprocess.run(
        [sys.executable, "-m", "epistat", "domain-estimate", "--data", str(data), "--spec", str(spec)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )


@pytest.mark.integration
@pytest.mark.parametrize("use_fpc", [False, True])
def test_domain_cli_includes_zero_contribution_clusters(tmp_path, use_fpc):
    # PSU labels repeat between strata. The third PSU of stratum A has no observed domain outcome.
    data = tmp_path / "frame.csv"
    with data.open("w", newline="", encoding="utf-8") as out:
        rows = csv.writer(out)
        rows.writerow(["h", "id", "w", "in_d", "y", "size"])
        rows.writerows([["A", "01", 1, 1, 0, 12], ["A", "1", 2, 1, 1, 12], ["A", "2", 1, 1, "", 12],
                        ["B", "01", 1, 1, 1, 10], ["B", "1", 2, 1, 0, 10], ["B", "1", 3, 0, 1, 10]])
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"schema": 1, "design": {"stratum": "h", "psu": "id", "weight": "w",
                                "fpc": "size" if use_fpc else None}, "domain": "in_d", "outcome": "y",
                                "unit": "proportion", "ci": "two-sided untruncated 95% Wald t, df = number of contributing stratum/PSU pairs minus contributing strata; Taylor ratio linearization under complete first-stage design"}), encoding="utf-8")
    result = invoke(data, spec)
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert [values[k] for k in ("n_design", "n_domain", "n_observed", "n_missing", "n_psu",
                                "n_contributing_psu", "df", "sum_w_observed")] == [6, 5, 4, 1, 5, 4, 2, 6]
    # Horvitz-Thompson residual totals inside A are (-.5,1,0) and inside B (.5,-1).
    var_a = 1.5 * sum((x - 1/6)**2 for x in [-.5, 1, 0])
    var_b = 2 * sum((x + .25)**2 for x in [.5, -1])
    se = math.sqrt(var_a * (1-3/12 if use_fpc else 1) + var_b * (1-2/10 if use_fpc else 1)) / 6
    assert values["estimate"] == pytest.approx(.5)
    assert values["se"] == pytest.approx(se)
    assert [values["ci_low"], values["ci_high"]] == pytest.approx([.5-t.ppf(.975,2)*se, .5+t.ppf(.975,2)*se])


@pytest.mark.integration
@pytest.mark.parametrize("bad_column", ["outcome", "fpc"])
def test_domain_cli_rejects_invalid_design_input(tmp_path, bad_column):
    rows = [["A", "1", 1, 1, 0, 5], ["A", "2", 1, 1, 1, 5],
            ["B", "1", 1, 1, 0, 6], ["B", "2", 1, 1, 1, 6]]
    if bad_column == "outcome":
        rows[0][4] = 2
    else:
        rows[1][5] = 8
    data = tmp_path / "frame.csv"
    with data.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["h", "p", "w", "d", "y", "N"])
        writer.writerows(rows)
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"schema": 1, "design": {"stratum": "h", "psu": "p", "weight": "w", "fpc": "N"},
                                "unit": "proportion", "domain": "d", "outcome": "y"}), encoding="utf-8")
    checked = invoke(data, spec)
    assert checked.returncode != 0
    assert not checked.stdout.strip()
