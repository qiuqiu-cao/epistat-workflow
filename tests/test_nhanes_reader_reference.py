import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd
import pytest

from epistat import core, data


@pytest.fixture(scope="module")
def existing_nhanes_tables(tmp_path_factory):
    raw = core.ROOT / "studies/survey_missingness/data/raw"
    paths = {name: raw / (name + ".xpt") for name in ["DEMO_I", "BPX_I", "BMX_I"]}
    if not all(path.is_file() for path in paths.values()):
        pytest.skip("Optional offline real-NHANES reference: complete existing raw files are unavailable")
    work = tmp_path_factory.mktemp("NHANES独立读回")
    output = work / "haven_reference.json"
    rows = work / "haven_reference_rows.csv"
    script = Path(__file__).parent / "check_nhanes_reader.R"
    proc = subprocess.run([core.rscript_path(), "--vanilla", str(script), str(raw), str(output), str(rows)],
                          env=core.r_environment(), cwd=core.ROOT, capture_output=True, timeout=60)
    assert proc.returncode == 0, proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
    tables = {name: data.decode_xpt(path.read_bytes()) for name, path in paths.items()}
    return tables, json.loads(output.read_text(encoding="utf-8")), pd.read_csv(rows)


@pytest.mark.integration
def test_real_nhanes_zero_weights_match_haven(existing_nhanes_tables):
    tables, reference, _ = existing_nhanes_tables
    demo = tables["DEMO_I"]
    assert len(demo) == reference["demo_rows"] == 9971
    assert int((demo.WTMEC2YR == 0).sum()) == reference["zero_mec_weights"] == 427
    assert np.array_equal(demo.loc[demo.RIDSTATR == 1, "WTMEC2YR"].to_numpy(), np.zeros(427))
    assert reference["interview_only_weight_values"] == 0
    counts = [int((tables["BPX_I"][name] == 0).sum()) for name in ["BPXSY1", "BPXSY2", "BPXSY3"]]
    assert counts == reference["bpx_systolic_zero_counts"]


@pytest.mark.integration
def test_real_nhanes_domain_counts_and_sbp_match_haven(existing_nhanes_tables):
    tables, reference, expected_rows = existing_nhanes_tables
    merged = data.merge_tables(tables["DEMO_I"], tables["BPX_I"], tables["BMX_I"])
    adults = merged[merged.z >= 20]
    assert len(merged) == reference["examined_positive_weight"] == 9544
    assert len(adults) == reference["adult_examined"] == 5474
    assert int(adults.x.isna().sum()) == reference["bmi_missing_adults"] == 68
    assert int(adults.y.isna().sum()) == reference["sbp_missing_adults"] == 159
    assert int(adults[["x", "y"]].notna().all(axis=1).sum()) == reference["adult_observed_bmi_sbp"] == 5263
    assert int(adults.y.notna().sum()) == reference["analysis_domain_n"] == 5315
    assert int(merged.y.notna().sum()) == reference["full_design_sbp_nonmissing"] == 7362
    assert merged.y.mean() == pytest.approx(reference["sbp_all_valid_mean"], abs=1e-10)
    assert adults.y.mean() == pytest.approx(reference["sbp_adult_valid_mean"], abs=1e-10)
    actual = merged.set_index("id").sort_index()
    expected = expected_rows.set_index("SEQN").sort_index()
    assert actual.index.tolist() == expected.index.tolist()
    for actual_column, expected_column in [("x", "BMXBMI"), ("y", "SBP"), ("z", "RIDAGEYR"), ("weight", "WTMEC2YR")]:
        np.testing.assert_allclose(actual[actual_column], expected[expected_column], rtol=1e-12,
                                   atol=1e-10, equal_nan=True)
